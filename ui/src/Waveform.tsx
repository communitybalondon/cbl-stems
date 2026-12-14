import { useEffect, useRef, useState, type MouseEvent, type RefObject } from "react";

export type Grid = { bars: number[]; beats: number[] }; // times in seconds
export type View = { start: number; end: number }; // the part of the song on screen, in seconds

// Draws one stem's waveform for the visible part of the song, over faint beat and bar lines.
// Click to move the playhead.
export default function Waveform({
  peaks,
  duration,
  view,
  colour,
  dim,
  grid,
  onSeek,
}: {
  peaks: Float32Array | undefined;
  duration: number;
  view: View;
  colour: string;
  dim: boolean;
  grid: Grid | null;
  onSeek: (t: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useSize(canvas);
  const span = Math.max(1e-6, view.end - view.start);

  useEffect(() => {
    const c = canvas.current;
    if (!c || !size.w) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * dpr);
    c.height = Math.round(size.h * dpr);
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, c.width, c.height);
    const xOf = (t: number) => Math.round(((t - view.start) / span) * c.width);

    if (grid && grid.beats.length > 1) {
      const beatPx = ((grid.beats[grid.beats.length - 1] - grid.beats[0]) / (grid.beats.length - 1) / span) * c.width;
      if (beatPx >= 6 * dpr) {
        g.fillStyle = "rgba(255,255,255,0.035)";
        for (const t of grid.beats) if (t >= view.start && t <= view.end) g.fillRect(xOf(t), 0, 1, c.height);
      }
      if (beatPx * 3 >= 4 * dpr) {
        g.fillStyle = "rgba(255,255,255,0.09)";
        for (const t of grid.bars) if (t >= view.start && t <= view.end) g.fillRect(xOf(t), 0, Math.max(1, dpr), c.height);
      }
    }

    if (!peaks || !duration) return;
    const buckets = peaks.length / 2;
    const perSecond = buckets / duration;
    const mid = c.height / 2;
    const scale = mid * 0.95;
    g.fillStyle = colour;
    g.globalAlpha = dim ? 0.25 : 0.9;
    for (let x = 0; x < c.width; x++) {
      const t0 = view.start + (x / c.width) * span;
      const t1 = view.start + ((x + 1) / c.width) * span;
      const a = Math.floor(t0 * perSecond);
      const b = Math.min(buckets, Math.max(a + 1, Math.floor(t1 * perSecond)));
      if (a >= buckets || a < 0) continue;
      let min = 0;
      let max = 0;
      for (let i = a; i < b; i++) {
        if (peaks[i * 2] < min) min = peaks[i * 2];
        if (peaks[i * 2 + 1] > max) max = peaks[i * 2 + 1];
      }
      const top = mid - Math.min(1, max) * scale;
      const h = Math.max(1, (Math.min(1, max) - Math.max(-1, min)) * scale);
      g.fillRect(x, top, 1, h);
    }
    g.globalAlpha = 1;
  }, [peaks, duration, view.start, span, colour, dim, size, grid]);

  return (
    <div className="wave" onMouseDown={(e) => onSeek(view.start + fracOf(e) * span)}>
      <canvas ref={canvas} />
      {!peaks && <div className="wave-loading">loading…</div>}
    </div>
  );
}

export function fracOf(e: MouseEvent<HTMLElement> | globalThis.MouseEvent, el?: HTMLElement): number {
  const target = el ?? (e.currentTarget as HTMLElement);
  const r = target.getBoundingClientRect();
  return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
}

export function useSize(ref: RefObject<HTMLElement | null>) {
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const target = el instanceof HTMLCanvasElement ? el.parentElement! : el;
    const ro = new ResizeObserver(() => setSize({ w: target.clientWidth, h: target.clientHeight }));
    ro.observe(target);
    return () => ro.disconnect();
  }, [ref]);
  return size;
}
