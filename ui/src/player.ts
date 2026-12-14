// Plays all stems of a song in sync with the Web Audio API.
//
// Each stem: AudioBufferSourceNode -> GainNode (volume, mute) -> StereoPannerNode -> master -> speakers.
// All sources are started at the same audio-clock time, so they stay sample-locked.
// A source can only be started once, so pause/seek stop them and make new ones.

type Channel = {
  buffer: AudioBuffer;
  gain: GainNode;
  pan: StereoPannerNode;
  source: AudioBufferSourceNode | null;
};

const START_DELAY = 0.05; // seconds: lets every source be scheduled before the start time

export class Player {
  readonly ctx: AudioContext;
  private master: GainNode;
  private channels = new Map<string, Channel>();
  private playing = false;
  private startedAt = 0; // audio-clock time when playback (re)started
  private offset = 0; // song position at startedAt
  duration = 0;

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
  }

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

  private add(stem: string, buffer: AudioBuffer) {
    const gain = this.ctx.createGain();
    const pan = this.ctx.createStereoPanner();
    gain.connect(pan).connect(this.master);
    this.channels.set(stem, { buffer, gain, pan, source: null });
    this.duration = Math.max(this.duration, buffer.duration);
  }

  buffer(stem: string): AudioBuffer | undefined {
    return this.channels.get(stem)?.buffer;
  }

  get isPlaying() {
    return this.playing;
  }

  /** Current song position in seconds. */
  get position(): number {
    if (!this.playing) return this.offset;
    const t = this.offset + Math.max(0, this.ctx.currentTime - this.startedAt);
    return Math.min(t, this.duration);
  }

  async play() {
    if (this.playing || this.channels.size === 0) return;
    await this.ctx.resume();
    if (this.offset >= this.duration - 0.01) this.offset = 0; // at the end: start again
    const when = this.ctx.currentTime + START_DELAY;
    for (const ch of this.channels.values()) {
      const src = this.ctx.createBufferSource();
      src.buffer = ch.buffer;
      src.connect(ch.gain);
      src.start(when, Math.min(this.offset, ch.buffer.duration));
      ch.source = src;
    }
    this.startedAt = when;
    this.playing = true;
  }

  pause() {
    if (!this.playing) return;
    this.offset = this.position;
    this.stopSources();
    this.playing = false;
  }

  seek(seconds: number) {
    const wasPlaying = this.playing;
    if (wasPlaying) this.pause();
    this.offset = Math.max(0, Math.min(seconds, this.duration));
    if (wasPlaying) void this.play();
  }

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

  /** How much memory the decoded audio takes (float32 samples). */
  memoryBytes(): number {
    let total = 0;
    for (const ch of this.channels.values()) total += ch.buffer.length * ch.buffer.numberOfChannels * 4;
    return total;
  }

  close() {
    this.stopSources();
    this.playing = false;
    this.channels.clear();
    void this.ctx.close();
  }

  private stopSources() {
    for (const ch of this.channels.values()) {
      if (ch.source) {
        try {
          ch.source.stop();
        } catch {
          /* already stopped */
        }
        ch.source.disconnect();
        ch.source = null;
      }
    }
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
