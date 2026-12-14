import { useEffect, useRef, useState, type MouseEvent, type RefObject } from "react";
import { formatTime } from "./api";

// Draws one stem's waveform (whole song, fitted to the width). Click to move the playhead.
export default function Waveform({
  peaks,
  colour,
  dim,
  onSeek,
}: {
  peaks: Float32Array | undefined;
  colour: string;
  dim: boolean;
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
  }, [peaks, colour, dim, size]);

  return (
    <div className="wave" onMouseDown={(e) => onSeek(fracOf(e))}>
      <canvas ref={canvas} />
      {!peaks && <div className="wave-loading">loading…</div>}
    </div>
  );
}

export function TimeRuler({ duration, onSeek }: { duration: number; onSeek: (frac: number) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const size = useSize(box);
  const ticks: number[] = [];
  if (duration > 0 && size.w > 0) {
    const steps = [1, 2, 5, 10, 15, 30, 60, 120];
    const step = steps.find((s) => (s / duration) * size.w >= 56) ?? 300;
    for (let t = 0; t <= duration; t += step) ticks.push(t);
  }
  return (
    <div className="wave ruler" ref={box} onMouseDown={(e) => onSeek(fracOf(e))}>
      {ticks.map((t) => (
        <span key={t} style={{ left: `${(t / duration) * 100}%` }}>
          {formatTime(t)}
        </span>
      ))}
    </div>
  );
}

function fracOf(e: MouseEvent<HTMLElement>): number {
  const r = e.currentTarget.getBoundingClientRect();
  return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
}

function useSize(ref: RefObject<HTMLElement | null>) {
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
