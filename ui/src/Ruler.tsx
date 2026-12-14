import { useRef, type MouseEvent as ReactMouseEvent } from "react";
import { formatTime, type ChordSegment } from "./api";
import type { Loop } from "./player";
import { fracOf, useSize } from "./Waveform";

const DRAG_PIXELS = 4; // moving less than this is a click (seek), more is a loop drag

type RulerProps = {
  duration: number;
  downbeats: number[] | null; // in this run's time; null = no analysis (show seconds)
  snap: (t: number, free: boolean) => number;
  onSeek: (t: number) => void;
  onLoopDrag: (loop: Loop | null) => void; // live preview while dragging
  onLoopSet: (loop: Loop) => void; // mouse released
};

// Bar numbers (or seconds, before analysis). Click = jump there, drag = set the A–B loop.
export function Ruler({ duration, downbeats, snap, onSeek, onLoopDrag, onLoopSet }: RulerProps) {
  const box = useRef<HTMLDivElement>(null);
  const size = useSize(box);

  const marks: { t: number; label: string }[] = [];
  if (duration > 0 && size.w > 0) {
    if (downbeats && downbeats.length > 1) {
      const barPx = ((downbeats[downbeats.length - 1] - downbeats[0]) / (downbeats.length - 1) / duration) * size.w;
      const every = [1, 2, 4, 8, 16, 32].find((n) => n * barPx >= 26) ?? 64;
      downbeats.forEach((t, i) => {
        if (i % every === 0 && t >= 0 && t <= duration) marks.push({ t, label: String(i + 1) });
      });
    } else {
      const steps = [1, 2, 5, 10, 15, 30, 60, 120];
      const step = steps.find((s) => (s / duration) * size.w >= 56) ?? 300;
      for (let t = 0; t <= duration; t += step) marks.push({ t, label: formatTime(t) });
    }
  }

  function onMouseDown(e: ReactMouseEvent<HTMLDivElement>) {
    const el = e.currentTarget;
    const x0 = e.clientX;
    const t0 = fracOf(e) * duration;
    let dragging = false;
    const range = (ev: MouseEvent): Loop => {
      const t1 = fracOf(ev, el) * duration;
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
      {marks.map((m) => (
        <span key={m.t} style={{ left: `${(m.t / duration) * 100}%` }}>
          {m.label}
        </span>
      ))}
    </div>
  );
}

// The detected chords, one box per chord, under the ruler. The one playing now is highlighted.
export function ChordStrip({
  segments,
  duration,
  position,
  onSeek,
}: {
  segments: ChordSegment[];
  duration: number;
  position: number;
  onSeek: (t: number) => void;
}) {
  return (
    <div className="wave chords">
      {segments
        .filter((s) => s.chord !== "N" && s.end > 0 && s.start < duration)
        .map((s) => {
          const a = Math.max(0, s.start);
          const now = position >= s.start && position < s.end;
          return (
            <div
              key={`${s.start}-${s.chord}`}
              className={`chord ${now ? "now" : ""}`}
              style={{ left: `${(a / duration) * 100}%`, width: `${((Math.min(s.end, duration) - a) / duration) * 100}%` }}
              title={`${s.chord} (${formatTime(s.start, true)})`}
              onMouseDown={(e) => {
                e.stopPropagation();
                onSeek(a);
              }}
            >
              {s.chord}
            </div>
          );
        })}
    </div>
  );
}
