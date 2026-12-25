import { useEffect, useRef, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { formatTime } from "./api";
import { PlayIcon, StartIcon } from "./Icons";
import type { Loop } from "./player";
import { fracOf, useSize, type View } from "./Waveform";

/** The whole song at the bottom of the screen: click to go there, drag the box to move what's on screen. */
export function Overview({
  peaks,
  duration,
  view,
  position,
  loop,
  loading,
  onSeek,
  onPan,
}: {
  peaks: Float32Array | null; // one height (0..1) per slice of the song
  duration: number;
  view: View;
  position: number;
  loop: Loop | null;
  loading: { done: number; of: number } | null;
  onSeek: (t: number) => void;
  onPan: (start: number) => void;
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
    if (!peaks?.length) return;
    g.fillStyle = "#8c9296";
    for (let x = 0; x < c.width; x++) {
      const a = Math.floor((x / c.width) * peaks.length);
      const b = Math.max(a + 1, Math.floor(((x + 1) / c.width) * peaks.length));
      let top = 0;
      for (let i = a; i < b && i < peaks.length; i++) top = Math.max(top, peaks[i]);
      const h = Math.max(dpr, top * c.height * 0.94);
      g.fillRect(x, (c.height - h) / 2, 1, h);
    }
  }, [peaks, size]);

  const pct = (t: number) => `${Math.max(0, Math.min(1, t / (duration || 1))) * 100}%`;
  const zoomed = duration > 0 && view.end - view.start < duration - 0.01;

  function onMouseDown(e: ReactMouseEvent<HTMLDivElement>) {
    if (!duration) return;
    const el = e.currentTarget;
    const x0 = e.clientX;
    const t0 = fracOf(e) * duration;
    const inside = zoomed && t0 >= view.start && t0 <= view.end;
    const from = view.start;
    let dragging = false;
    const move = (ev: MouseEvent) => {
      if (!dragging && Math.abs(ev.clientX - x0) < 4) return;
      dragging = true;
      if (inside) onPan(from + (fracOf(ev, el) - fracOf(e.nativeEvent, el)) * duration);
      else onSeek(fracOf(ev, el) * duration);
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      if (!dragging) onSeek(t0);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }

  return (
    <div className="overview" onMouseDown={onMouseDown} title={zoomed ? "Click: go there · Drag the box: move along the song" : "Click: go there"}>
      <canvas ref={canvas} />
      {loop && <div className="looped" style={{ left: pct(loop.start), right: `calc(100% - ${pct(loop.end)})` }} />}
      {zoomed && <div className="window" style={{ left: pct(view.start), right: `calc(100% - ${pct(view.end)})` }} />}
      {loading ? (
        <div className="loading">
          <i style={{ width: `${(loading.done / loading.of) * 100}%` }} />
          <span>
            Loading stems, {loading.done} of {loading.of}
          </span>
        </div>
      ) : (
        <div className="head" style={{ left: pct(position) }} />
      )}
    </div>
  );
}

export default function Transport({
  ready,
  playing,
  onStart,
  onPlay,
  barBeat,
  position,
  duration,
  chord,
  nextChord,
  overview,
  facts,
  masterDb,
  setMasterDb,
  masterLabel,
  panelOpen,
  togglePanel,
}: {
  ready: boolean;
  playing: boolean;
  onStart: () => void;
  onPlay: () => void;
  barBeat: string | null; // "42.4"; null without beats
  position: number;
  duration: number;
  chord?: string;
  nextChord?: string;
  overview: ReactNode;
  facts: ReactNode; // key, tempo, time signature
  masterDb: number;
  setMasterDb: (db: number) => void;
  masterLabel: string;
  panelOpen: boolean;
  togglePanel: () => void;
}) {
  return (
    <footer className="transport" aria-label="Transport">
      <div className="go">
        <button title="Back to the start, or the loop's start (Home)" aria-label="Back to the start" onClick={onStart} disabled={!ready}>
          <StartIcon />
        </button>
        <button
          className={`play ${playing ? "playing" : ""}`}
          title="Play / pause (Space)"
          aria-label={playing ? "Pause" : "Play"}
          onClick={(e) => {
            onPlay();
            e.currentTarget.blur(); // so Space isn't also a click on it
          }}
          disabled={!ready}
        >
          <PlayIcon playing={playing} />
        </button>
      </div>
      <div className="clock" title={barBeat ? "Bar and beat, then the time" : undefined}>
        {barBeat ? (
          <>
            {barBeat}{" "}
            <span>
              {formatTime(position, true)} of {formatTime(duration)}
            </span>
          </>
        ) : (
          <>
            {formatTime(position, true)} <span>of {formatTime(duration)}</span>
          </>
        )}
      </div>
      <div className="chord-now" title="The chord now, then the next one">
        {chord} {nextChord && <span>{nextChord}</span>}
      </div>
      {overview}
      <div className="facts">{facts}</div>
      <label className="master" title="Master volume (double-click: 0 dB)">
        Master
        <input
          type="range"
          min={-60}
          max={6}
          step={0.5}
          value={masterDb}
          onChange={(e) => setMasterDb(Number(e.target.value))}
          onDoubleClick={() => setMasterDb(0)}
        />
        <span className="db">{masterLabel}</span>
      </label>
      <button className="panel-btn" aria-pressed={panelOpen} onClick={togglePanel} title="Speed, key, loop and click">
        {panelOpen ? "Hide practice" : "Practice"}
      </button>
    </footer>
  );
}
