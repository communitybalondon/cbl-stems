// Plays all stems of a song in sync with the Web Audio API.
//
// Each stem has its own volume (GainNode) and pan (StereoPannerNode) before the master.
// Two ways of feeding them, so normal playback is never touched by time-stretching:
//   - speed 100%: one AudioBufferSourceNode per stem, all started on the same audio-clock
//     time (sample-locked). A source can only be started once, so pause/seek make new ones.
//   - any other speed: ONE Signalsmith Stretch node with 2 channels per stem (12 for 6 stems).
//     One node means every stem is stretched with the same timing, so they stay locked
//     together and still add up to the song.
// The A-B loop works the same in both, and a click can play on the detected beats.

import SignalsmithStretch from "signalsmith-stretch";

type StretchNode = AudioWorkletNode & {
  addBuffers(buffers: Float32Array[]): Promise<number>;
  schedule(change: Record<string, number | boolean>): Promise<unknown>;
  latency(): Promise<number>;
};

type Channel = {
  buffer: AudioBuffer;
  gain: GainNode;
  pan: StereoPannerNode;
  source: AudioBufferSourceNode | null;
};

export type Loop = { start: number; end: number };

const START_DELAY = 0.05; // seconds: lets everything be scheduled before the start time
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

  private stretch: StretchNode | null = null;
  private stretchReady: Promise<StretchNode> | null = null;
  private stretchLatency = 0;
  private usingStretch = false;

  private clickGain: GainNode;
  private clickBeats: number[] = [];
  private clickNumbers: number[] = [];
  private clickOn = false;
  private clickScheduledUntil = 0; // audio-clock time up to which clicks are scheduled
  private clickTimer: Worker | null = null;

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
  }

  // --- loading ------------------------------------------------------------------------
  /** Download and decode one stem. Tries FLAC first, then WAV (for browsers that can't decode FLAC). */
  async load(stem: string, urls: string[], signal: AbortSignal): Promise<void> {
    let lastError: unknown = null;
    for (const url of urls) {
      try {
        const res = await fetch(url, { signal });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        const data = await res.arrayBuffer();
        const buffer = await this.ctx.decodeAudioData(data);
        this.add(stem, buffer);
        return;
      } catch (e) {
        if (signal.aborted) throw e;
        lastError = e;
      }
    }
    throw new Error(`Couldn't load ${stem}: ${lastError}`);
  }

  /** Use audio that's already decoded (e.g. switching back to a separation played a moment ago). */
  addDecoded(stem: string, buffer: AudioBuffer) {
    this.add(stem, buffer);
  }

  private add(stem: string, buffer: AudioBuffer) {
    const gain = this.ctx.createGain();
    const pan = this.ctx.createStereoPanner();
    gain.connect(pan).connect(this.master);
    this.channels.set(stem, { buffer, gain, pan, source: null });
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

  /** The original buffers play untouched unless the speed or the key is changed. */
  private needsStretch(rate = this.rate, semitones = this.semitones) {
    return rate !== 1 || semitones !== 0;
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
      void this.stretch!.schedule({ output: when, outputTime: when, rate, semitones });
      this.rate = rate;
      this.semitones = semitones;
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
        src.buffer = ch.buffer;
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
      void this.stretch!.schedule({
        output: when,
        outputTime: when,
        active: true,
        input: from,
        rate: this.rate,
        semitones: this.semitones,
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
    if (this.usingStretch && this.stretch) {
      void this.stretch.schedule({ output: when, outputTime: when, active: false });
    }
    this.usingStretch = false;
  }

  /** Create the stretch node the first time the speed or key is changed (this doubles the audio memory). */
  private ensureStretch(): Promise<StretchNode> {
    if (this.stretchReady) return this.stretchReady;
    this.stretchReady = (async () => {
      const stems = this.order.length ? this.order : [...this.channels.keys()];
      const n = stems.length * 2;
      const node = (await SignalsmithStretch(this.ctx, {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [n],
        channelCount: 2,
      })) as StretchNode;
      // Channels 2i and 2i+1 are stem i (left, right).
      const length = Math.max(...stems.map((s) => this.channels.get(s)!.buffer.length));
      const arrays: Float32Array[] = [];
      for (const s of stems) {
        const b = this.channels.get(s)!.buffer;
        for (let c = 0; c < 2; c++) {
          const data = new Float32Array(length);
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
      this.stretchLatency = (await node.latency()) || 0;
      this.stretch = node;
      return node;
    })();
    return this.stretchReady;
  }

  // --- mixer --------------------------------------------------------------------------
  /** gain is linear (0 = silent); pan is -1 (left) .. 1 (right). Changes are smoothed to avoid clicks. */
  setChannel(stem: string, gain: number, pan: number) {
    const ch = this.channels.get(stem);
    if (!ch) return;
    const now = this.ctx.currentTime;
    ch.gain.gain.setTargetAtTime(gain, now, 0.015);
    ch.pan.pan.setTargetAtTime(pan, now, 0.015);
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
    if (on && !this.clickTimer) {
      // A worker keeps ticking even when the tab is in the background (page timers get slowed down).
      const code = "setInterval(() => postMessage(0), 25);";
      this.clickTimer = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })));
      this.clickTimer.onmessage = () => this.scheduleClicks();
    }
    this.resetClicks();
  }

  private resetClicks() {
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
    for (const ch of this.channels.values()) total += ch.buffer.length * ch.buffer.numberOfChannels * 4;
    return this.stretch ? total * 2 : total;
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
