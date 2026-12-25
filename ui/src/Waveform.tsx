import { useEffect, useRef, useState, type MouseEvent, type RefObject } from "react";
import { cssColour, useTheme } from "./theme";

export type Grid = { bars: number[]; beats: number[] }; // times in seconds
export type GridLines = "off" | "bars" | "beats";
export type View = { start: number; end: number }; // the part of the song on screen, in seconds

/** Bar and beat lines over a drawing; when zoomed out, only every 2nd, 4th... bar, so they stay apart. */
export function drawGrid(g: CanvasRenderingContext2D, grid: Grid, lines: GridLines, view: View, w: number, h: number, dpr: number) {
  if (lines === "off" || grid.beats.length < 2) return;
  const span = Math.max(1e-6, view.end - view.start);
  const xOf = (t: number) => Math.round(((t - view.start) / span) * w);
  const line = Math.max(1, Math.round(dpr));
  const beatPx = ((grid.beats[grid.beats.length - 1] - grid.beats[0]) / (grid.beats.length - 1) / span) * w;
  if (lines === "beats" && beatPx >= 7 * dpr) {
    g.fillStyle = cssColour("--gr2");
    for (const t of grid.beats) if (t >= view.start && t <= view.end) g.fillRect(xOf(t), 0, line, h);
  }
  if (grid.bars.length < 2) return;
  const barPx = ((grid.bars[grid.bars.length - 1] - grid.bars[0]) / (grid.bars.length - 1) / span) * w;
  const every = barsApart(barPx / dpr);
  g.fillStyle = cssColour("--gr");
  grid.bars.forEach((t, i) => {
    if (i % every === 0 && t >= view.start && t <= view.end) g.fillRect(xOf(t), 0, line, h);
  });
}

/** Every how many bars there's a line and a number, for bars this many pixels wide. */
export const barsApart = (barPx: number): number => [1, 2, 4, 8, 16, 32].find((n) => n * barPx >= 30) ?? 64;

const DARK_BLOCK = 0.26; // how strong the block behind the waves is in the dark theme

// Draws one stem's waveform for the visible part of the song, with bar and beat lines.
// Light: dark waves on a block of the stem's colour; dark: bright waves on a deep shade of it.
// Click to move the playhead.
export default function Waveform({
  peaks,
  duration,
  view,
  colour,
  dim,
  faint = false,
  grid,
  lines,
  onSeek,
}: {
  peaks: Float32Array | undefined;
  duration: number;
  view: View;
  colour: string;
  dim: boolean; // not heard (muted, or another stem is soloed)
  faint?: boolean; // a group's own lane, above its parts
  grid: Grid | null;
  lines: GridLines;
  onSeek: (t: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useSize(canvas);
  const theme = useTheme();
  const span = Math.max(1e-6, view.end - view.start);

  useEffect(() => {
    const c = canvas.current;
    if (!c || !size.w) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * dpr);
    c.height = Math.round(size.h * dpr);
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, c.width, c.height);
    const finish = () => {
      g.globalAlpha = 1;
      if (grid) drawGrid(g, grid, lines, view, c.width, c.height, dpr);
    };
    g.globalAlpha = dim ? 0.22 : faint ? 0.6 : 1;
    {
      const gap = Math.round(2 * dpr);
      g.fillStyle = colour;
      const wave = g.globalAlpha;
      if (theme === "dark") g.globalAlpha = wave * DARK_BLOCK;
      g.fillRect(0, gap, c.width, c.height - 2 * gap);
      g.globalAlpha = wave;
    }
    if (!peaks || !duration) return finish();
    const buckets = peaks.length / 2;
    const perSecond = buckets / duration;
    const mid = c.height / 2;
    const scale = mid * 0.92;
    g.fillStyle = theme === "light" ? "rgba(22,24,26,0.78)" : colour;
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
    finish();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [peaks, duration, view.start, span, colour, dim, faint, size, grid, lines, theme]);

  return (
    <div className="wave" onMouseDown={(e) => onSeek(view.start + fracOf(e) * span)}>
      <canvas ref={canvas} />
      {!peaks && <div className="wave-loading">Loading…</div>}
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
