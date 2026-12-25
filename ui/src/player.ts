// Plays all stems of a song in sync with the Web Audio API.
//
// Each stem has its own volume (GainNode) and pan (StereoPannerNode) before the master.
// Two ways of feeding them, so normal playback is never touched by time-stretching:
//   - speed 100%: one AudioBufferSourceNode per stem, all started on the same audio-clock
//     time (sample-locked). A source can only be started once, so pause/seek make new ones.
//   - any other speed or key: Signalsmith Stretch, 2 channels per stem in one node, so every
//     stem is stretched with the same timing and they stay locked together. The drums get a
//     node of their own (same settings, same timing, same latency), so a key change can leave
//     them at their own pitch: cymbals and snare don't go dull when the song is tuned down.
// Pitch options: "keep tone" turns on the stretcher's formant compensation (voices and
// instruments keep their natural colour when the key changes, like Elastique's formant mode).
// High quality: the engine renders the key change with Rubber Band (pitch_hq.py); useBaked()
// swaps those files in at the same spot. They already carry the key change, so at 100% speed
// they play untouched; any other key goes back to the live stretcher straight away.
// The A-B loop works the same in both, and a click can play on the detected beats.

import SignalsmithStretch from "signalsmith-stretch";

type StretchNode = AudioWorkletNode & {
  addBuffers(buffers: Float32Array[]): Promise<number>;
  schedule(change: Record<string, number | boolean>): Promise<unknown>;
  latency(): Promise<number>;
};

type Channel = {
  buffer: AudioBuffer;
  baked: AudioBuffer | null; // the high-quality render for bakedSemis, if in use
  gain: GainNode;
  pan: StereoPannerNode;
  groupPan: StereoPannerNode;
  source: AudioBufferSourceNode | null;
};

export type Loop = { start: number; end: number };

const START_DELAY = 0.05;
const FORMANT_BASE_HZ = 120; // keep tone: rough fundamental for the formant analysis (0 = track it) // seconds: lets everything be scheduled before the start time
const MP3_LEAD = 1105; // samples: LAME's delay (576) + the decoder's (529)
const CLICK_AHEAD = 0.15; // seconds of clicks scheduled in advance

export class Player {
  readonly ctx: AudioContext;
  private master: GainNode;
  private channels = new Map<string, Channel>();
  private order: string[] = [];
  private playing = false;
  private startedAt = 0; // audio-clock time when playback (re)started
  private offset = 0; // song position at startedAt
  private rate = 1;
  private semitones = 0; // key change
  private loop: Loop | null = null;
  duration = 0;

  private stretch: StretchNode | null = null; // every stem except the drums
  private drumStretch: StretchNode | null = null; // the drums, when the song has them
  private stretchReady: Promise<StretchNode> | null = null;
  private keepTone = true;
  private drumsKeepPitch = true;
  private bakedSemis: number | null = null; // key change the baked buffers carry
  private stretchGen = 0; // bumped when the stretch nodes are dropped, so a late setup throws itself away
  private stretchLatency = 0;
  private usingStretch = false;

  private clickGain: GainNode;
  private clickBeats: number[] = [];
  private clickNumbers: number[] = [];
  private clickOn = false;
  private clickScheduledUntil = 0; // audio-clock time up to which clicks are scheduled
  private clickTimer: Worker | null = null;
  // Note player: the piano roll's notes played with a simple tone, on the same clock as the
  // click (so it follows speed, loops and seeks). Notes: [start, end, pitch, velocity], sorted.
  private noteGain: GainNode;
  private noteList: number[][] = [];
  private noteShift = 0; // semitones added (the key change)
  private notesOn = false;
  private notesScheduledUntil = 0;
  private noteVoices: { osc: OscillatorNode[]; env: GainNode; end: number }[] = [];

  constructor(sampleRate: number) {
    // Matching the stems' sample rate means the browser doesn't resample them on load.
    let ctx: AudioContext;
    try {
      ctx = new AudioContext({ sampleRate, latencyHint: "playback" });
    } catch {
      ctx = new AudioContext({ latencyHint: "playback" });
    }
    this.ctx = ctx;
    this.master = ctx.createGain();
    this.master.connect(ctx.destination);
    // The click bypasses the master, so it's still heard with every stem muted.
    this.clickGain = ctx.createGain();
    this.clickGain.gain.value = 0.5;
    this.clickGain.connect(ctx.destination);
    this.noteGain = ctx.createGain(); // also bypasses the master (heard with the stems muted)
    this.noteGain.gain.value = 0.35;
    this.noteGain.connect(ctx.destination);
  }

  // --- loading ------------------------------------------------------------------------
  /** Download and decode one stem. Tries FLAC first, then WAV (for browsers that can't decode FLAC).
   *  seconds: for MP3s (the web version), how long the audio really is. */
  async load(stem: string, urls: string[], signal: AbortSignal, seconds?: number): Promise<void> {
    let lastError: unknown = null;
    for (const url of urls) {
      try {
        const res = await fetch(url, { signal });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        const data = await res.arrayBuffer();
        const buffer = await this.ctx.decodeAudioData(data);
        this.add(stem, seconds ? this.withoutPadding(buffer, seconds) : buffer);
        return;
      } catch (e) {
        if (signal.aborted) throw e;
        lastError = e;
      }
    }
    throw new Error(`Couldn't load ${stem}: ${lastError}`);
  }

  /** MP3 encoding puts about 25 ms of silence before the audio and some after it. Most browsers take
   *  it off (then the length is right); one that doesn't leaves whole 1152-sample frames. Either way
   *  the result starts with the song and has its length, so beats, notes and stems line up. */
  private withoutPadding(b: AudioBuffer, seconds: number): AudioBuffer {
    const want = Math.round(seconds * b.sampleRate);
    if (b.length === want) return b;
    const lead = b.length > want + MP3_LEAD && b.length % 1152 === 0 ? MP3_LEAD : 0;
    const out = this.ctx.createBuffer(b.numberOfChannels, want, b.sampleRate);
    for (let c = 0; c < b.numberOfChannels; c++) out.copyToChannel(b.getChannelData(c).subarray(lead, lead + want), c);
    return out;
  }

  /** Use audio that's already decoded (e.g. switching back to a separation played a moment ago). */
  addDecoded(stem: string, buffer: AudioBuffer) {
    this.add(stem, buffer);
  }

  private add(stem: string, buffer: AudioBuffer) {
    const gain = this.ctx.createGain();
    const pan = this.ctx.createStereoPanner();
    const groupPan = this.ctx.createStereoPanner(); // the pan of the group a part belongs to
    gain.connect(pan).connect(groupPan).connect(this.master);
    this.channels.set(stem, { buffer, baked: null, gain, pan, groupPan, source: null });
    this.duration = Math.max(this.duration, buffer.duration);
  }

  /** Call once every stem is loaded, with the stems in a fixed order. */
  setOrder(stems: string[]) {
    this.order = stems.filter((s) => this.channels.has(s));
  }

  buffer(stem: string): AudioBuffer | undefined {
    return this.channels.get(stem)?.buffer;
  }

  get isPlaying() {
    return this.playing;
  }

  get speed() {
    return this.rate;
  }

  /** The buffer a stem plays from: the high-quality render if in use, else the original. */
  private playBuffer(ch: Channel): AudioBuffer {
    return ch.baked ?? ch.buffer;
  }

  /** Key change still to apply live to the pitched stems (0 when a render already has it). */
  private mainSemis(semitones = this.semitones): number {
    const baked = [...this.channels.entries()].some(([s, ch]) => s !== "drums" && ch.baked);
    return baked && this.bakedSemis !== null ? semitones - this.bakedSemis : semitones;
  }

  private drumSemis(semitones = this.semitones): number {
    const d = this.channels.get("drums");
    if (d?.baked && this.bakedSemis !== null) return semitones - this.bakedSemis;
    return this.drumsKeepPitch ? 0 : semitones;
  }

  /** The buffers play untouched unless the speed or a (live) key change needs the stretcher. */
  private needsStretch(rate = this.rate, semitones = this.semitones) {
    const drumsApart = this.channels.has("drums") && this.channels.size > 1;
    return rate !== 1 || this.mainSemis(semitones) !== 0 || (drumsApart && this.drumSemis(semitones) !== 0);
  }

  // --- the clock ----------------------------------------------------------------------
  /** Song position at a given audio-clock time (now, by default). */
  positionAt(time: number): number {
    if (!this.playing) return this.offset;
    const raw = this.offset + Math.max(0, time - this.startedAt) * this.rate;
    return Math.min(this.wrap(raw), this.duration);
  }

  get position(): number {
    return this.positionAt(this.ctx.currentTime);
  }

  /**
   * Audio-clock time of the sound leaving the speakers right now. currentTime runs ahead of
   * what you hear by the output latency (a few ms on built-in speakers, 150-250 ms on
   * Bluetooth/AirPods), so anything drawn on screen (playhead, current chord) uses this.
   */
  heardTime(): number {
    const ctx = this.ctx;
    let t = ctx.currentTime - (ctx.outputLatency || ctx.baseLatency || 0);
    try {
      const ts = ctx.getOutputTimestamp();
      if (ts.contextTime && ts.performanceTime) t = ts.contextTime + (performance.now() - ts.performanceTime) / 1000;
    } catch {
      /* older browsers: use the latency estimate above */
    }
    return Math.min(t, ctx.currentTime);
  }

  /** Song position of what you're hearing now (for the display). */
  get heardPosition(): number {
    return this.positionAt(this.heardTime());
  }

  /** How far the audio output lags behind the audio clock, in ms. */
  outputLatencyMs(): number {
    return Math.max(0, Math.round((this.ctx.currentTime - this.heardTime()) * 1000));
  }

  /** Inside an active loop, positions past its end come round again from its start. */
  private wrap(raw: number): number {
    const l = this.loop;
    if (!l || this.offset >= l.end || raw < l.end) return raw;
    const len = l.end - l.start;
    return l.start + ((raw - l.end) % len);
  }

  // --- transport ----------------------------------------------------------------------
  async play() {
    if (this.playing || this.channels.size === 0) return;
    await this.ctx.resume();
    if (this.offset >= this.duration - 0.01) this.offset = this.loop ? this.loop.start : 0;
    if (this.loop && this.offset >= this.loop.end) this.offset = this.loop.start;
    const useStretch = this.needsStretch();
    if (useStretch) await this.ensureStretch();
    const when = this.ctx.currentTime + (useStretch ? Math.max(START_DELAY, this.stretchLatency) : START_DELAY);
    this.startedAt = when;
    this.playing = true;
    this.startEngine(when, this.offset);
    this.resetClicks();
  }

  pause() {
    if (!this.playing) return;
    this.offset = this.position;
    this.stopEngine(this.ctx.currentTime);
    this.playing = false;
    this.resetClicks();
  }

  seek(seconds: number) {
    const wasPlaying = this.playing;
    if (wasPlaying) this.pause();
    this.offset = Math.max(0, Math.min(seconds, this.duration));
    if (wasPlaying) void this.play();
  }

  /** null = no loop. Changing the loop while playing restarts from the current position. */
  setLoop(loop: Loop | null) {
    const same = (a: Loop | null, b: Loop | null) => a?.start === b?.start && a?.end === b?.end;
    if (same(loop, this.loop)) return;
    const wasPlaying = this.playing;
    const pos = this.position;
    if (wasPlaying) this.pause();
    this.loop = loop && loop.end - loop.start > 0.05 ? loop : null;
    this.offset = pos;
    if (wasPlaying) void this.play();
  }

  /** 1 = normal speed (pitch never changes). */
  setSpeed(rate: number) {
    return this.retune(Math.max(0.25, Math.min(2, rate)), this.semitones);
  }

  /** Key change in semitones (speed unchanged). */
  setTranspose(semitones: number) {
    return this.retune(this.rate, Math.max(-12, Math.min(12, Math.round(semitones))));
  }

  private async retune(rate: number, semitones: number) {
    if (rate === this.rate && semitones === this.semitones) return;
    // A render made for another key: back to the originals (live) before changing.
    if (this.bakedSemis !== null && semitones !== this.bakedSemis) await this.useBaked(null);
    const needStretch = this.needsStretch(rate, semitones);
    if (!this.playing) {
      this.rate = rate;
      this.semitones = semitones;
      if (needStretch && this.order.length) await this.ensureStretch(); // get it ready for Play (once all stems are loaded)
      return;
    }
    if (needStretch) await this.ensureStretch();
    // Hand over at a time slightly ahead, at the position the old speed reaches by then.
    const when = this.ctx.currentTime + (needStretch ? Math.max(START_DELAY, this.stretchLatency) : START_DELAY);
    const pos = this.positionAt(when);
    if (needStretch && this.usingStretch) {
      // already stretching: just change the rate/pitch, smoothly
      this.rate = rate;
      this.semitones = semitones;
      this.scheduleAll(when, { rate });
    } else {
      this.stopEngine(when);
      this.rate = rate;
      this.semitones = semitones;
      this.startEngine(when, pos);
    }
    this.offset = pos;
    this.startedAt = when;
    this.resetClicks();
  }

  private startEngine(when: number, from: number) {
    if (!this.needsStretch()) {
      for (const ch of this.channels.values()) {
        const src = this.ctx.createBufferSource();
        src.buffer = this.playBuffer(ch);
        if (this.loop) {
          src.loop = true;
          src.loopStart = this.loop.start;
          src.loopEnd = this.loop.end;
        }
        src.connect(ch.gain);
        src.start(when, Math.min(from, ch.buffer.duration));
        ch.source = src;
      }
      this.usingStretch = false;
    } else {
      const l = this.loop;
      this.scheduleAll(when, {
        active: true,
        input: from,
        rate: this.rate,
        loopStart: l ? l.start : 0,
        loopEnd: l ? l.end : 0,
      });
      this.usingStretch = true;
    }
  }

  private stopEngine(when: number) {
    for (const ch of this.channels.values()) {
      if (ch.source) {
        try {
          ch.source.stop(when);
        } catch {
          /* already stopped */
        }
        const src = ch.source;
        src.onended = () => src.disconnect();
        ch.source = null;
      }
    }
    if (this.usingStretch) this.scheduleAll(when, { active: false });
    this.usingStretch = false;
  }

  /** The same change on both stretch nodes, with each one's pitch settings added. */
  private scheduleAll(when: number, change: Record<string, number | boolean>) {
    const base = { output: when, outputTime: when, ...change };
    const main = this.mainSemis();
    void this.stretch?.schedule({
      ...base,
      semitones: main,
      formantCompensation: this.keepTone && main !== 0,
      // A fixed rough fundamental instead of tracking one: on mixed instruments the tracking
      // jumps about, which made big key changes wobble (measured: 7% steadier at -4/-6).
      formantBaseHz: FORMANT_BASE_HZ,
    });
    void this.drumStretch?.schedule({
      ...base,
      semitones: this.drumSemis(),
      formantCompensation: false,
    });
  }

  /**
   * keepTone: formant compensation on key changes. drumsKeepPitch: key changes leave the drums
   * alone (speed changes still apply to them). Both can change while playing.
   */
  setPitchOptions(opts: { keepTone?: boolean; drumsKeepPitch?: boolean }) {
    if (opts.keepTone !== undefined) this.keepTone = opts.keepTone;
    if (opts.drumsKeepPitch !== undefined) this.drumsKeepPitch = opts.drumsKeepPitch;
    if (!this.playing) return;
    if (this.needsStretch() !== this.usingStretch) this.restartHere();
    else if (this.usingStretch) this.scheduleAll(this.ctx.currentTime + START_DELAY, {});
  }

  /** Stop and start again at the same spot (after the way of playing changed). */
  private restartHere() {
    const pos = this.position;
    this.pause();
    this.offset = pos;
    void this.play();
  }

  /**
   * Use high-quality renders of a key change (stem -> buffer, made for `semitones`), or go
   * back to the originals (null). Swapped at the current spot.
   */
  async useBaked(semitones: number | null, buffers?: Map<string, AudioBuffer>) {
    if (semitones === null && this.bakedSemis === null) return;
    const wasPlaying = this.playing;
    const pos = this.position;
    if (wasPlaying) this.pause();
    for (const [stem, ch] of this.channels) ch.baked = semitones !== null ? (buffers?.get(stem) ?? null) : null;
    this.bakedSemis = semitones;
    this.dropStretch();
    this.offset = pos;
    if (this.needsStretch() && this.order.length) await this.ensureStretch();
    if (wasPlaying) await this.play();
  }

  get bakedKey(): number | null {
    return this.bakedSemis;
  }

  /** Forget the stretch nodes (they hold copies of the buffers); made again when needed. */
  private dropStretch() {
    for (const node of [this.stretch, this.drumStretch]) {
      if (!node) continue;
      node.disconnect();
      void (node as unknown as { dropBuffers?: () => Promise<unknown> }).dropBuffers?.();
    }
    this.stretch = null;
    this.drumStretch = null;
    this.stretchReady = null;
    this.usingStretch = false;
    this.stretchGen++;
  }

  /** Create the stretch node the first time the speed or key is changed (this doubles the audio memory). */
  private ensureStretch(): Promise<StretchNode> {
    if (this.stretchReady) return this.stretchReady;
    const gen = this.stretchGen;
    this.stretchReady = (async () => {
      const stems = this.order.length ? this.order : [...this.channels.keys()];
      // The drums go on their own node only if there's something else to keep pitched.
      const drums = stems.includes("drums") && stems.length > 1 ? ["drums"] : [];
      const pitched = stems.filter((s) => !drums.includes(s));
      const length = Math.max(...stems.map((s) => this.playBuffer(this.channels.get(s)!).length));
      const main = await this.makeStretch(pitched, length);
      const drumNode = drums.length ? await this.makeStretch(drums, length) : null;
      // Both nodes have the same settings, so the same latency: they stay sample-aligned.
      this.stretchLatency = (await main.latency()) || 0;
      if (drumNode) this.stretchLatency = Math.max(this.stretchLatency, (await drumNode.latency()) || 0);
      if (gen !== this.stretchGen) {
        // the buffers changed while this was being set up: these nodes are out of date
        main.disconnect();
        drumNode?.disconnect();
        return main;
      }
      this.stretch = main;
      this.drumStretch = drumNode;
      return main;
    })();
    return this.stretchReady;
  }

  /** One stretch node playing the given stems: channels 2i and 2i+1 are stem i (left, right). */
  private async makeStretch(stems: string[], length: number): Promise<StretchNode> {
    const n = stems.length * 2;
    const node = (await SignalsmithStretch(this.ctx, {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [n],
      channelCount: 2,
    })) as StretchNode;
    const arrays: Float32Array[] = [];
    for (const s of stems) {
      const b = this.playBuffer(this.channels.get(s)!);
      for (let c = 0; c < 2; c++) {
        const data = new Float32Array(length); // equal lengths, so every stem lines up
        data.set(b.getChannelData(Math.min(c, b.numberOfChannels - 1)));
        arrays.push(data);
      }
    }
    await node.addBuffers(arrays);
    const split = this.ctx.createChannelSplitter(n);
    node.connect(split);
    stems.forEach((s, i) => {
      const merge = this.ctx.createChannelMerger(2);
      split.connect(merge, 2 * i, 0);
      split.connect(merge, 2 * i + 1, 1);
      merge.connect(this.channels.get(s)!.gain);
    });
    return node;
  }

  // --- mixer --------------------------------------------------------------------------
  /** gain is linear (0 = silent); pan is -1 (left) .. 1 (right). Changes are smoothed to avoid clicks. */
  setChannel(stem: string, gain: number, pan: number, groupPan = 0) {
    const ch = this.channels.get(stem);
    if (!ch) return;
    const now = this.ctx.currentTime;
    ch.gain.gain.setTargetAtTime(gain, now, 0.015);
    ch.pan.pan.setTargetAtTime(pan, now, 0.015);
    ch.groupPan.pan.setTargetAtTime(groupPan, now, 0.015);
  }

  setMaster(gain: number) {
    this.master.gain.setTargetAtTime(gain, this.ctx.currentTime, 0.015);
  }

  // --- metronome ----------------------------------------------------------------------
  /** Beat times (in this run's time) and their numbers in the bar (1 = downbeat). */
  setBeats(beats: number[], numbers: number[]) {
    this.clickBeats = beats;
    this.clickNumbers = numbers;
    this.resetClicks();
  }

  setClick(on: boolean, gain: number) {
    this.clickGain.gain.setTargetAtTime(gain, this.ctx.currentTime, 0.015);
    if (on === this.clickOn) return;
    this.clickOn = on;
    if (on) this.ensureTicker();
    this.resetClicks();
  }

  /** A worker keeps ticking even when the tab is in the background (page timers get slowed down). */
  private ensureTicker() {
    if (this.clickTimer) return;
    const code = "setInterval(() => postMessage(0), 25);";
    this.clickTimer = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })));
    this.clickTimer.onmessage = () => {
      this.scheduleClicks();
      this.scheduleNotes();
    };
  }

  /** Play these notes along (null = stop). shift: semitones to add; gain: linear. */
  setNotes(notes: number[][] | null, shift: number, gain = 0.35) {
    this.noteGain.gain.setTargetAtTime(gain, this.ctx.currentTime, 0.015);
    const list = notes ?? [];
    const changed = list !== this.noteList || shift !== this.noteShift || !!notes !== this.notesOn;
    this.noteList = list;
    this.noteShift = shift;
    this.notesOn = !!notes && list.length > 0;
    if (this.notesOn) this.ensureTicker();
    if (changed) this.resetNotes();
  }

  private resetNotes() {
    this.notesScheduledUntil = 0;
    const now = this.ctx.currentTime;
    for (const v of this.noteVoices) {
      v.env.gain.cancelScheduledValues(now);
      v.env.gain.setTargetAtTime(0, now, 0.01);
      for (const o of v.osc) {
        try {
          o.stop(now + 0.05);
        } catch {
          /* not started yet or done */
        }
      }
    }
    this.noteVoices = [];
  }

  private scheduleNotes() {
    if (!this.notesOn || !this.playing || this.noteList.length === 0) return;
    const now = this.ctx.currentTime;
    const from = Math.max(now, this.notesScheduledUntil, this.startedAt);
    const to = now + CLICK_AHEAD;
    if (to <= from) return;
    const p0 = this.positionAt(from);
    const span = (to - from) * this.rate;
    const pieces: [number, number, number, number][] = []; // [song start, song end, clock time of start, cut-off]
    const l = this.loop;
    if (l && this.offset < l.end && p0 + span > l.end) {
      pieces.push([p0, l.end, from, l.end]);
      pieces.push([l.start, l.start + (p0 + span - l.end), from + (l.end - p0) / this.rate, l.end]);
    } else {
      pieces.push([p0, p0 + span, from, l && this.offset < l.end ? l.end : Infinity]);
    }
    const notes = this.noteList;
    for (const [a, b, t0, cut] of pieces) {
      let lo = 0;
      let hi = notes.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (notes[mid][0] < a) lo = mid + 1;
        else hi = mid;
      }
      for (let i = lo; i < notes.length && notes[i][0] < b; i++) {
        const [s, e, p, v] = notes[i];
        const dur = Math.min(Math.min(e, cut) - s, 4) / this.rate;
        if (dur > 0.01) this.noteVoice(t0 + (s - a) / this.rate, dur, p + this.noteShift, v ?? 0.8);
      }
    }
    this.notesScheduledUntil = to;
    this.noteVoices = this.noteVoices.filter((x) => x.end > now);
  }

  /** A soft electric-piano-ish tone: a triangle plus a quiet sine an octave up, quick decay. */
  private noteVoice(time: number, dur: number, midi: number, velocity: number) {
    const f = 440 * Math.pow(2, (midi - 69) / 12);
    const env = this.ctx.createGain();
    const peak = 0.12 + 0.18 * Math.min(1, velocity);
    env.gain.setValueAtTime(0, time);
    env.gain.linearRampToValueAtTime(peak, time + 0.006);
    env.gain.setTargetAtTime(peak * 0.45, time + 0.006, 0.25);
    env.gain.setTargetAtTime(0, time + dur, 0.05);
    const a = this.ctx.createOscillator();
    a.type = "triangle";
    a.frequency.value = f;
    const b = this.ctx.createOscillator();
    b.frequency.value = f * 2;
    const bGain = this.ctx.createGain();
    bGain.gain.value = 0.25;
    a.connect(env);
    b.connect(bGain).connect(env);
    env.connect(this.noteGain);
    const end = time + dur + 0.3;
    for (const o of [a, b]) {
      o.start(time);
      o.stop(end);
    }
    a.onended = () => env.disconnect();
    this.noteVoices.push({ osc: [a, b], env, end });
  }

  private resetClicks() {
    this.resetNotes();
    this.clickScheduledUntil = 0;
    // Clicks already scheduled past a pause/seek are stopped by muting the old voices.
    for (const v of this.clickVoices) {
      try {
        v.stop();
      } catch {
        /* already done */
      }
    }
    this.clickVoices = [];
  }

  private clickVoices: OscillatorNode[] = [];

  private scheduleClicks() {
    if (!this.clickOn || !this.playing || this.clickBeats.length === 0) return;
    const now = this.ctx.currentTime;
    const from = Math.max(now, this.clickScheduledUntil, this.startedAt);
    const to = now + CLICK_AHEAD;
    if (to <= from) return;
    // Song positions covered by [from, to): one stretch, or two if the loop wraps inside it.
    const p0 = this.positionAt(from);
    const span = (to - from) * this.rate;
    const pieces: [number, number, number][] = []; // [song start, song end, clock time of song start]
    const l = this.loop;
    if (l && this.offset < l.end && p0 + span > l.end) {
      pieces.push([p0, l.end, from]);
      pieces.push([l.start, l.start + (p0 + span - l.end), from + (l.end - p0) / this.rate]);
    } else {
      pieces.push([p0, p0 + span, from]);
    }
    for (const [a, b, t0] of pieces) {
      // first beat at or after a
      let lo = 0;
      let hi = this.clickBeats.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (this.clickBeats[mid] < a) lo = mid + 1;
        else hi = mid;
      }
      for (let i = lo; i < this.clickBeats.length && this.clickBeats[i] < b; i++) {
        this.click(t0 + (this.clickBeats[i] - a) / this.rate, this.clickNumbers[i] === 1);
      }
    }
    this.clickScheduledUntil = to;
    this.clickVoices = this.clickVoices.filter((v) => (v as unknown as { _end: number })._end > now);
  }

  private click(time: number, accent: boolean) {
    const osc = this.ctx.createOscillator();
    const env = this.ctx.createGain();
    osc.frequency.value = accent ? 1760 : 1175;
    env.gain.setValueAtTime(0, time);
    env.gain.linearRampToValueAtTime(accent ? 1 : 0.6, time + 0.002);
    env.gain.exponentialRampToValueAtTime(0.001, time + 0.06);
    osc.connect(env).connect(this.clickGain);
    osc.start(time);
    osc.stop(time + 0.07);
    (osc as unknown as { _end: number })._end = time + 0.07;
    osc.onended = () => env.disconnect();
    this.clickVoices.push(osc);
  }

  // --- housekeeping -------------------------------------------------------------------
  /** How much memory the decoded audio takes (float32 samples), counting the stretch copy if made. */
  memoryBytes(): number {
    let total = 0;
    let baked = 0;
    for (const ch of this.channels.values()) {
      total += ch.buffer.length * ch.buffer.numberOfChannels * 4;
      if (ch.baked) baked += ch.baked.length * ch.baked.numberOfChannels * 4;
    }
    return total + baked + (this.stretch ? total : 0);
  }

  close() {
    this.stopEngine(this.ctx.currentTime);
    this.playing = false;
    this.clickTimer?.terminate();
    this.channels.clear();
    void this.ctx.close();
  }
}

export function dbToGain(db: number): number {
  return db <= -60 ? 0 : Math.pow(10, db / 20);
}

/** The waveform of several buffers played together (a split group's parts add up to the stem). */
export function computeSumPeaks(buffers: AudioBuffer[], buckets = 3000): Float32Array {
  const out = new Float32Array(buckets * 2);
  const len = Math.min(...buffers.map((b) => b.length));
  const per = len / buckets;
  for (let c = 0; c < Math.min(...buffers.map((b) => b.numberOfChannels)); c++) {
    const chans = buffers.map((b) => b.getChannelData(c));
    for (let b = 0; b < buckets; b++) {
      const end = Math.min(len, Math.floor((b + 1) * per));
      for (let i = Math.floor(b * per); i < end; i++) {
        let v = 0;
        for (const data of chans) v += data[i];
        if (v < out[b * 2]) out[b * 2] = v;
        else if (v > out[b * 2 + 1]) out[b * 2 + 1] = v;
      }
    }
  }
  return out;
}

/** Min/max per bucket, for drawing a waveform. Both channels are combined. */
export function computePeaks(buffer: AudioBuffer, buckets = 3000): Float32Array {
  const out = new Float32Array(buckets * 2);
  const len = buffer.length;
  const per = len / buckets;
  const chans = Array.from({ length: buffer.numberOfChannels }, (_, i) => buffer.getChannelData(i));
  for (let b = 0; b < buckets; b++) {
    const start = Math.floor(b * per);
    const end = Math.min(len, Math.floor((b + 1) * per));
    let min = 0;
    let max = 0;
    for (const data of chans) {
      for (let i = start; i < end; i++) {
        const v = data[i];
        if (v < min) min = v;
        else if (v > max) max = v;
      }
    }
    out[b * 2] = min;
    out[b * 2 + 1] = max;
  }
  return out;
}
