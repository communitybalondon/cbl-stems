import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent } from "react";
import { stemColour, formatTime, type Job } from "./api";
import { usesFlats } from "./music";
import { JobProgress } from "./SeparateDialog";
import { useSize, type View } from "./Waveform";

type NoteFile = { stem: string; run: string; start: number; notes: [number, number, number, number][] };
type Grid = { beats: number[]; downbeats: number[]; numbers: number[] };

const KEYS_WIDTH = 56; // px: the keyboard, at the right edge of the left column
const LABEL_W = 30; // px: octave names (C2, C3...) to the left of the keys, readable at any zoom
const ROW_MIN = 3; // px per semitone (vertical zoom range)
const ROW_MAX = 30;
const PANEL_MIN = 120; // px: height of the scrolling area (drag its bottom edge)
const PANEL_MAX = 1000;
const SAVED = "cbl-stems.pianoRoll"; // vertical zoom + panel height, remembered in this browser

function loadSaved(): { rowPx: number; fit: boolean; panelH: number } {
  const d = { rowPx: 9, fit: true, panelH: 380 };
  try {
    const v = JSON.parse(localStorage.getItem(SAVED) ?? "{}");
    return { rowPx: Number(v.rowPx) || d.rowPx, fit: v.fit ?? d.fit, panelH: Number(v.panelH) || d.panelH };
  } catch {
    return d;
  }
}
const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));
const SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
const BLACK = new Set([1, 3, 6, 8, 10]);
const MAJOR = [0, 2, 4, 5, 7, 9, 11];
const MINOR = [0, 2, 3, 5, 7, 8, 10];
const PC: Record<string, number> = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };

export function noteName(midi: number, flats: boolean): string {
  return `${(flats ? FLAT_NAMES : SHARP_NAMES)[((midi % 12) + 12) % 12]}${Math.floor(midi / 12) - 1}`;
}

type Props = {
  slug: string;
  jobs: Job[];
  stems: string[]; // the run's stems
  view: View;
  duration: number;
  position: number; // what you hear (run time)
  grid: Grid | null;
  keyName: string | null; // as shown (after key change)
  transpose: number;
  controlsWidth: number;
  onSeek: (t: number) => void;
  onTimeWheel: (e: WheelEvent, x: number, width: number) => void;
};

// The piano roll: the notes of one or two stems, on the same time axis as the lanes above.
export default function PianoRoll(props: Props) {
  const { slug, jobs, stems, view, position, grid, keyName, transpose, controlsWidth, onSeek, onTimeWheel } = props;
  const pitched = stems.filter((s) => s !== "drums");
  const [available, setAvailable] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [files, setFiles] = useState<Record<string, NoteFile>>({});
  const saved = useMemo(loadSaved, []);
  const [zoom, setZoom] = useState(saved.rowPx); // px per semitone when not fitting (may be fractional while wheeling)
  const [fit, setFit] = useState(saved.fit); // fit the notes' range into the panel height
  const [panelH, setPanelH] = useState(saved.panelH);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => {
    fetch(`/api/songs/${encodeURIComponent(slug)}/notes`)
      .then((r) => r.json())
      .then((d: { available: string[] }) => {
        setAvailable(d.available);
        setFiles({});
        setChosen((c) => {
          const still = c.filter((s) => d.available.includes(s));
          if (still.length) return still;
          const first = ["piano", "bass", "vocals", "guitar", "other"].find((s) => d.available.includes(s));
          return first ? [first] : [];
        });
      })
      .catch((e) => setError(String(e)));
  }, [slug]);
  useEffect(load, [load]);

  const job = jobs.find((j) => j.slug === slug && j.kind === "notes" && (j.state === "queued" || j.state === "running"));
  const doneCount = jobs.filter((j) => j.slug === slug && j.kind === "notes" && j.state === "done").length;
  const failed = [...jobs].reverse().find((j) => j.slug === slug && j.kind === "notes" && j.state === "failed");
  useEffect(() => {
    if (doneCount) load();
  }, [doneCount, load]);

  useEffect(() => {
    for (const stem of chosen) {
      if (files[stem]) continue;
      fetch(`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(stem)}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${stem}: ${r.status}`))))
        .then((d: NoteFile) => setFiles((f) => ({ ...f, [stem]: d })))
        .catch((e) => setError(String(e)));
    }
  }, [chosen, files, slug]);

  async function findNotes(which: string[] | null) {
    setError("");
    const r = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slugs: [slug], kind: "notes", stems: which }),
    });
    if (!r.ok) setError((await r.json()).detail ?? "Couldn't start.");
  }

  function toggle(stem: string, e: ReactMouseEvent) {
    setInfo("");
    setChosen((c) => {
      if (c.includes(stem)) return c.length > 1 ? c.filter((s) => s !== stem) : c;
      // Shift/Cmd-click adds a second stem on top; a plain click shows just this one.
      if (e.shiftKey || e.metaKey || e.ctrlKey) return [...c, stem].slice(-2);
      return [stem];
    });
  }

  // --- what to draw ---------------------------------------------------------------------
  const flats = usesFlats(keyName);
  const layers = chosen.filter((s) => files[s]).map((s) => ({ stem: s, notes: files[s].notes }));
  const [lo, hi] = useMemo(() => {
    let a = 127;
    let b = 0;
    for (const l of layers) for (const n of l.notes) {
      a = Math.min(a, n[2] + transpose);
      b = Math.max(b, n[2] + transpose);
    }
    if (a > b) return [48, 72];
    return [Math.max(0, a - 2), Math.min(127, b + 2)];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layers.map((l) => l.stem + l.notes.length).join(), transpose]);
  const rows = hi - lo + 1;
  const rowPx = fit ? clamp(Math.floor(panelH / rows), ROW_MIN, ROW_MAX) : clamp(Math.round(zoom), ROW_MIN, ROW_MAX);
  const height = rows * rowPx;
  useEffect(() => {
    try {
      localStorage.setItem(SAVED, JSON.stringify({ rowPx: Math.round(zoom), fit, panelH }));
    } catch {
      /* private mode etc.: just not remembered */
    }
  }, [zoom, fit, panelH]);

  // Vertical zoom keeps the pitch under the mouse (or the middle of the panel) where it is.
  const scroller = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ pitch: number; y: number } | null>(null);
  function zoomRows(next: number, clientY?: number) {
    const sc = scroller.current;
    if (sc) {
      const r = sc.getBoundingClientRect();
      const y = clientY === undefined ? Math.min(sc.clientHeight, height) / 2 : clientY - r.top;
      anchor.current = { pitch: hi + 1 - (sc.scrollTop + y) / rowPx, y };
    }
    setFit(false);
    setZoom(clamp(next, ROW_MIN, ROW_MAX));
  }
  useLayoutEffect(() => {
    const sc = scroller.current;
    const a = anchor.current;
    anchor.current = null;
    if (sc && a) sc.scrollTop = (hi + 1 - a.pitch) * rowPx - a.y;
    else if (sc && fit) sc.scrollTop = 0;
  }, [rowPx, fit, hi]);
  const scale = useMemo(() => {
    if (!keyName) return null;
    const [tonic, mode] = keyName.split(" ");
    if (!(tonic in PC)) return null;
    return { tonic: PC[tonic], pcs: new Set((mode === "minor" ? MINOR : MAJOR).map((i) => (PC[tonic] + i) % 12)) };
  }, [keyName]);

  const rollBox = useRef<HTMLDivElement>(null);
  const size = useSize(rollBox);
  const staticCanvas = useRef<HTMLCanvasElement>(null);
  const liveCanvas = useRef<HTMLCanvasElement>(null);
  const keysCanvas = useRef<HTMLCanvasElement>(null);
  const span = Math.max(1e-6, view.end - view.start);
  const yOf = (p: number) => (hi - p) * rowPx; // top of the row for pitch p

  // Background rows, beat/bar lines and the notes: redrawn when the view or the notes change.
  useEffect(() => {
    const c = staticCanvas.current;
    if (!c || !size.w) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * dpr);
    c.height = Math.round(height * dpr);
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, size.w, height);
    for (let p = lo; p <= hi; p++) {
      const pc = ((p % 12) + 12) % 12;
      let fill = BLACK.has(pc) ? "rgba(0,0,0,0.22)" : "rgba(255,255,255,0.015)";
      if (scale && scale.pcs.has(pc)) fill = pc === scale.tonic ? "rgba(245,185,66,0.10)" : "rgba(245,185,66,0.045)";
      g.fillStyle = fill;
      g.fillRect(0, yOf(p), size.w, rowPx);
      if (pc === 0) {
        g.fillStyle = "rgba(255,255,255,0.08)";
        g.fillRect(0, yOf(p) + rowPx - 1, size.w, 1);
      }
    }
    const xOf = (t: number) => ((t - view.start) / span) * size.w;
    if (grid) {
      const beatPx = grid.beats.length > 1 ? ((grid.beats[grid.beats.length - 1] - grid.beats[0]) / (grid.beats.length - 1) / span) * size.w : 0;
      if (beatPx >= 6) {
        g.fillStyle = "rgba(255,255,255,0.04)";
        for (const t of grid.beats) if (t >= view.start && t <= view.end) g.fillRect(Math.round(xOf(t)), 0, 1, height);
      }
      g.fillStyle = "rgba(255,255,255,0.11)";
      for (const t of grid.downbeats) if (t >= view.start && t <= view.end) g.fillRect(Math.round(xOf(t)), 0, 1, height);
    }
    layers.forEach((l, k) => {
      const colour = stemColour(l.stem);
      for (const [s, e, p, v] of l.notes) {
        if (e < view.start || s > view.end) continue;
        const pitch = p + transpose;
        if (pitch < lo || pitch > hi) continue;
        const x = xOf(s);
        const w = Math.max(2, xOf(e) - x - 1);
        g.globalAlpha = 0.45 + 0.55 * Math.min(1, v * 1.4);
        g.fillStyle = colour;
        if (k === 0) g.fillRect(x, yOf(pitch) + 1, w, rowPx - 2);
        else {
          g.strokeStyle = colour; // the second stem: outlined, so both stay readable
          g.lineWidth = 1.5;
          g.strokeRect(x + 0.75, yOf(pitch) + 1.75, w - 1.5, rowPx - 3.5);
        }
      }
    });
    g.globalAlpha = 1;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size.w, height, view.start, span, grid, layers.map((l) => l.stem + l.notes.length).join(), transpose, lo, hi, rowPx, scale]);

  // Notes sounding now: lit on the roll and on the keyboard (every frame while playing).
  const sounding = useMemo(() => {
    const out: { pitch: number; stem: string; k: number; s: number; e: number }[] = [];
    layers.forEach((l, k) => {
      for (const [s, e, p] of l.notes) if (s <= position && position < e) out.push({ pitch: p + transpose, stem: l.stem, k, s, e });
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [position, layers.map((l) => l.stem + l.notes.length).join(), transpose]);

  useEffect(() => {
    const c = liveCanvas.current;
    if (!c || !size.w) return;
    const dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(size.w * dpr) || c.height !== Math.round(height * dpr)) {
      c.width = Math.round(size.w * dpr);
      c.height = Math.round(height * dpr);
    }
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, size.w, height);
    const xOf = (t: number) => ((t - view.start) / span) * size.w;
    for (const n of sounding) {
      g.fillStyle = "rgba(255,255,255,0.85)";
      g.fillRect(xOf(n.s), yOf(n.pitch) + 1, Math.max(2, xOf(n.e) - xOf(n.s) - 1), rowPx - 2);
    }
    if (position >= view.start && position <= view.end) {
      g.fillStyle = "#fff";
      g.fillRect(Math.round(xOf(position)), 0, 2, height);
    }
    // keyboard
    const kc = keysCanvas.current;
    if (!kc) return;
    const KW = LABEL_W + KEYS_WIDTH;
    if (kc.width !== Math.round(KW * dpr) || kc.height !== Math.round(height * dpr)) {
      kc.width = Math.round(KW * dpr);
      kc.height = Math.round(height * dpr);
    }
    const kg = kc.getContext("2d")!;
    kg.setTransform(dpr, 0, 0, dpr, 0, 0);
    kg.clearRect(0, 0, KW, height);
    const lit = new Map(sounding.map((n) => [n.pitch, n.stem]));
    kg.font = "10px -apple-system, sans-serif";
    kg.textBaseline = "middle";
    kg.textAlign = "right";
    for (let p = lo; p <= hi; p++) {
      const pc = ((p % 12) + 12) % 12;
      const y = yOf(p);
      const on = lit.get(p);
      kg.fillStyle = on ? stemColour(on) : BLACK.has(pc) ? "#1b1d22" : "#d9dce3";
      kg.fillRect(LABEL_W, y + 0.5, BLACK.has(pc) ? KEYS_WIDTH * 0.62 : KEYS_WIDTH, Math.max(1, rowPx - 1));
      if (pc === 0) {
        kg.fillStyle = "#8a8f9a";
        kg.fillText(noteName(p, flats), LABEL_W - 5, clamp(y + rowPx / 2, 6, height - 6));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sounding, position, size.w, height, view.start, span, lo, hi, rowPx, flats]);

  // Wheel over the roll: same as over the lanes (pinch/Cmd+scroll zooms, sideways scroll moves).
  useEffect(() => {
    const el = rollBox.current;
    if (!el) return;
    const fn = (e: WheelEvent) => {
      if (e.altKey) return; // Option+scroll: vertical zoom (handled on the scroller)
      const r = el.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey || e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) onTimeWheel(e, e.clientX - r.left, r.width);
    };
    el.addEventListener("wheel", fn, { passive: false });
    return () => el.removeEventListener("wheel", fn);
  }, [onTimeWheel]);

  // Option/Alt+scroll anywhere on the roll, or pinch / Cmd+scroll over the keyboard: taller/shorter notes.
  const wheelZoom = useRef(zoomRows);
  wheelZoom.current = (next, y) => zoomRows(next, y);
  const rowNow = useRef(rowPx);
  rowNow.current = rowPx;
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const fn = (e: WheelEvent) => {
      const overKeys = (e.target as HTMLElement).closest(".pr-side");
      if (!(e.altKey || (overKeys && (e.ctrlKey || e.metaKey)))) return;
      e.preventDefault();
      const d = Math.abs(e.deltaY) > Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
      wheelZoom.current(rowNow.current * Math.exp(-d * (e.ctrlKey ? 0.012 : 0.004)), e.clientY);
    };
    el.addEventListener("wheel", fn, { passive: false });
    return () => el.removeEventListener("wheel", fn);
  }, []);

  // Drag the bar under the roll to make the panel taller or shorter.
  function startResize(e: ReactMouseEvent) {
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = Math.min(panelH, height);
    const move = (m: MouseEvent) => setPanelH(clamp(h0 + m.clientY - y0, PANEL_MIN, PANEL_MAX));
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }

  function onClick(e: ReactMouseEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const t = view.start + ((e.clientX - r.left) / r.width) * span;
    const pitch = hi - Math.floor((e.clientY - r.top) / rowPx);
    // a note under the mouse? (newest layer first)
    for (const l of [...layers].reverse()) {
      const hit = l.notes.find(([s, en, p]) => p + transpose === pitch && s - 0.02 <= t && t <= en + 0.02);
      if (hit) {
        const where = grid ? barBeat(grid, hit[0]) : "";
        setInfo(`${noteName(pitch, flats)} · ${l.stem} · ${formatTime(hit[0], true)}${where ? ` · ${where}` : ""} · ${((hit[1] - hit[0]) * 1000).toFixed(0)} ms`);
        onSeek(hit[0]);
        return;
      }
    }
    setInfo("");
    onSeek(t);
  }

  const missing = pitched.filter((s) => !available.includes(s));

  return (
    <section className="piano-roll">
      <div className="pr-head" style={{ gridTemplateColumns: `${controlsWidth}px 1fr` }}>
        <div className="pr-title">
          <h2>Piano roll</h2>
          <span className="pr-vzoom" title="Vertical zoom (also Option+scroll on the roll, or pinch over the keyboard)">
            <button className="zb" title="Shorter notes (see more octaves)" onClick={() => zoomRows(rowPx - 2)}>
              −
            </button>
            <input
              type="range"
              min={ROW_MIN}
              max={ROW_MAX}
              step={1}
              value={rowPx}
              onChange={(e) => zoomRows(Number(e.target.value))}
              aria-label="Vertical zoom"
            />
            <button className="zb" title="Taller notes" onClick={() => zoomRows(rowPx + 2)}>
              +
            </button>
            <button
              className={`zb fit ${fit ? "on" : ""}`}
              title="Fit all the notes into the panel height"
              onClick={() => setFit(true)}
            >
              Fit
            </button>
          </span>
        </div>
        <div className="pr-tools">
          {pitched.map((s) => (
            <button
              key={s}
              className={`stem-chip ${chosen.includes(s) ? "on" : ""}`}
              style={{ "--c": stemColour(s) } as CSSProperties}
              disabled={!available.includes(s)}
              onClick={(e) => toggle(s, e)}
              title={available.includes(s) ? "Show this stem (Shift-click: show it on top of the current one)" : "Notes not found yet"}
            >
              {s}
            </button>
          ))}
          <div className="spacer" />
          {info && <span className="pr-info">{info}</span>}
          {missing.length > 0 && !job && (
            <button className={available.length ? "small" : "small primary"} onClick={() => findNotes(missing)}>
              Find notes{available.length ? ` (${missing.join(", ")})` : ""}
            </button>
          )}
          {chosen.map((s) => (
            <a
              key={s}
              className="button small"
              href={`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(s)}.mid?transpose=${transpose}`}
              title={`MIDI file of the ${s} notes${transpose ? ", in the changed key" : ""}`}
            >
              MIDI {s}
            </a>
          ))}
          {available.length > 0 && !job && (
            <button className="small ghost" onClick={() => findNotes(chosen)} title="Find the notes of the shown stems again">
              Again
            </button>
          )}
        </div>
      </div>
      {job && <JobProgress job={job} showTitle={false} />}
      {failed && !job && <div className="error-text">Finding notes failed: {failed.error}</div>}
      {error && <div className="error-text">{error}</div>}
      {available.length === 0 && !job && (
        <p className="muted small-text pr-empty">
          Find the notes each stem plays, to learn parts. Bass and vocals are shown one note at a time; piano, guitar and other
          with their chords. Takes a few seconds per stem.
        </p>
      )}
      {/* always in the page (hidden while empty), so its width is measured from the start */}
      {(
        <div
          className="pr-scroll"
          ref={scroller}
          style={{ display: layers.length ? undefined : "none", height: Math.min(panelH, height) + 1 }}
        >
          <div className="pr-body" style={{ gridTemplateColumns: `${controlsWidth}px 1fr`, height }}>
            <div className="pr-side">
              <canvas ref={keysCanvas} style={{ width: LABEL_W + KEYS_WIDTH, height }} />
            </div>
            <div className="pr-roll" ref={rollBox} onMouseDown={onClick}>
              <canvas ref={staticCanvas} style={{ width: "100%", height }} />
              <canvas ref={liveCanvas} style={{ width: "100%", height }} className="pr-live" />
            </div>
          </div>
        </div>
      )}
      {layers.length > 0 && <div className="pr-resize" onMouseDown={startResize} title="Drag to make the piano roll taller or shorter" />}
    </section>
  );
}

function barBeat(grid: Grid, t: number): string {
  let i = -1;
  for (let k = 0; k < grid.beats.length && grid.beats[k] <= t + 0.03; k++) i = k;
  if (i < 0) return "";
  let bar = 0;
  for (const d of grid.downbeats) if (d <= t + 0.03) bar++;
  return `bar ${bar} beat ${grid.numbers[i] ?? ""}`;
}
