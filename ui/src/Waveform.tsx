import { useEffect, useRef, useState, type MouseEvent, type RefObject } from "react";

export type Grid = { bars: number[]; beats: number[] }; // positions as fractions (0..1) of the song

// Draws one stem's waveform (whole song, fitted to the width), over faint beat and bar lines.
// Click to move the playhead.
export default function Waveform({
  peaks,
  colour,
  dim,
  grid,
  onSeek,
}: {
  peaks: Float32Array | undefined;
  colour: string;
  dim: boolean;
  grid: Grid | null;
  onSeek: (frac: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useSize(canvas);

  useEffect(() => {
    const c = canvas.current;
    if (!c || !size.w) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * dpr);
    c.height = Math.round(size.h * dpr);
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, c.width, c.height);

    if (grid) {
      const beatGap = grid.beats.length > 1 ? (grid.beats[1] - grid.beats[0]) * c.width : 0;
      if (beatGap >= 6 * dpr) {
        g.fillStyle = "rgba(255,255,255,0.035)";
        for (const f of grid.beats) g.fillRect(Math.round(f * c.width), 0, 1, c.height);
      }
      const barGap = grid.bars.length > 1 ? (grid.bars[1] - grid.bars[0]) * c.width : 0;
      if (barGap >= 4 * dpr) {
        g.fillStyle = "rgba(255,255,255,0.09)";
        for (const f of grid.bars) g.fillRect(Math.round(f * c.width), 0, 1, c.height);
      }
    }

    if (!peaks) return;
    const buckets = peaks.length / 2;
    const mid = c.height / 2;
    const scale = mid * 0.95;
    g.fillStyle = colour;
    g.globalAlpha = dim ? 0.25 : 0.9;
    for (let x = 0; x < c.width; x++) {
      const a = Math.floor((x / c.width) * buckets);
      const b = Math.max(a + 1, Math.floor(((x + 1) / c.width) * buckets));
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
  }, [peaks, colour, dim, size, grid]);

  return (
    <div className="wave" onMouseDown={(e) => onSeek(fracOf(e))}>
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
