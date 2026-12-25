import { useRef, type MouseEvent as ReactMouseEvent } from "react";
import { formatTime, type ChordSegment } from "./api";
import type { Loop } from "./player";
import { barsApart, fracOf, useSize, type View } from "./Waveform";

const DRAG_PIXELS = 4; // moving less than this is a click (seek), more is a loop drag

type RulerProps = {
  duration: number;
  view: View;
  downbeats: number[] | null; // in this run's time; null = no analysis (show seconds)
  loop: Loop | null;
  loopOn: boolean;
  snap: (t: number, free: boolean) => number;
  onSeek: (t: number) => void;
  onLoopDrag: (loop: Loop | null) => void; // live preview while dragging
  onLoopSet: (loop: Loop) => void; // mouse released
};

// Bar numbers (or seconds, before analysis). Click = jump there, drag = set the loop (shown as a gold band).
export function Ruler({ duration, view, downbeats, loop, loopOn, snap, onSeek, onLoopDrag, onLoopSet }: RulerProps) {
  const box = useRef<HTMLDivElement>(null);
  const size = useSize(box);
  const span = Math.max(1e-6, view.end - view.start);
  const inView = (t: number) => t >= view.start - 0.001 && t <= view.end;

  const marks: { t: number; label: string }[] = [];
  if (duration > 0 && size.w > 0) {
    if (downbeats && downbeats.length > 1) {
      const barPx = ((downbeats[downbeats.length - 1] - downbeats[0]) / (downbeats.length - 1) / span) * size.w;
      const every = barsApart(barPx);
      downbeats.forEach((t, i) => {
        if (i % every === 0 && t >= 0 && t <= duration && inView(t)) marks.push({ t, label: String(i + 1) });
      });
    } else {
      const steps = [1, 2, 5, 10, 15, 30, 60, 120];
      const step = steps.find((s) => (s / span) * size.w >= 56) ?? 300;
      for (let t = Math.ceil(view.start / step) * step; t <= view.end; t += step) marks.push({ t, label: formatTime(t) });
    }
  }

  function onMouseDown(e: ReactMouseEvent<HTMLDivElement>) {
    const el = e.currentTarget;
    const x0 = e.clientX;
    const t0 = view.start + fracOf(e) * span;
    let dragging = false;
    const range = (ev: MouseEvent): Loop => {
      const t1 = view.start + fracOf(ev, el) * span;
      const a = snap(Math.min(t0, t1), ev.shiftKey);
      const b = snap(Math.max(t0, t1), ev.shiftKey);
      return { start: a, end: b };
    };
    const move = (ev: MouseEvent) => {
      if (!dragging && Math.abs(ev.clientX - x0) < DRAG_PIXELS) return;
      dragging = true;
      onLoopDrag(range(ev));
    };
    const up = (ev: MouseEvent) => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      if (dragging) {
        const l = range(ev);
        onLoopDrag(null);
        if (l.end - l.start > 0.05) onLoopSet(l);
      } else {
        onSeek(t0);
      }
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }

  return (
    <div className="wave ruler" ref={box} onMouseDown={onMouseDown} title="Click: jump there · Drag: set the loop (Shift: no snap)">
      {loop && loop.end > view.start && loop.start < view.end && (
        <div
          className={`loop-band ${loopOn ? "on" : ""}`}
          style={{
            left: `${(Math.max(0, loop.start - view.start) / span) * 100}%`,
            right: `${(Math.max(0, view.end - loop.end) / span) * 100}%`,
          }}
        />
      )}
      {marks.map((m) => (
        <span key={m.t} style={{ left: `${((m.t - view.start) / span) * 100}%` }}>
          {m.label}
        </span>
      ))}
    </div>
  );
}

// The detected chords, one box per chord, under the ruler. The one playing now is highlighted.
export function ChordStrip({
  segments,
  view,
  position,
  onSeek,
  selected,
}: {
  segments: ChordSegment[];
  view: View;
  position: number;
  onSeek: (t: number) => void;
  selected?: { start: number; end: number } | null; // shown as picked (the piano roll's chord inspector)
}) {
  const box = useRef<HTMLDivElement>(null);
  const size = useSize(box);
  const span = Math.max(1e-6, view.end - view.start);
  return (
    <div className="wave chords" ref={box}>
      {segments
        // "No chord" (a riff in unison, a break) is shown as N.C. when it lasts a while.
        .filter((s) => (s.chord !== "N" || s.end - s.start >= 1.5) && s.end > view.start && s.start < view.end)
        .map((s) => {
          const a = Math.max(view.start, s.start);
          const b = Math.min(view.end, s.end);
          const now = position >= s.start && position < s.end;
          const name = s.chord === "N" ? "N.C." : s.chord;
          const fits = ((b - a) / span) * size.w >= 7 + name.length * 8; // no cut-off names: the tooltip has them
          return (
            <div
              key={`${s.start}-${s.chord}`}
              className={`chord ${now ? "now" : ""} ${s.chord === "N" ? "nc" : ""} ${selected && selected.start === s.start ? "sel" : ""}`}
              style={{ left: `${((a - view.start) / span) * 100}%`, width: `${((b - a) / span) * 100}%` }}
              title={`${s.chord === "N" ? "No chord" : s.chord} (${formatTime(s.start, true)})`}
              onMouseDown={(e) => {
                e.stopPropagation();
                onSeek(Math.max(0, s.start));
              }}
            >
              {fits && name}
            </div>
          );
        })}
    </div>
  );
}
