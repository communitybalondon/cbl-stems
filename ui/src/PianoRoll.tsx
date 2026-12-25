import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { stemColour, formatTime, type ChordSegment, type Job } from "./api";
import { fullName, kindOf, shortName } from "./tracks";
import { chordFromNotes, usesFlats, type NamedChord } from "./music";
import { FileLink, request, WEB } from "./request";
import { cssColour, useTheme } from "./theme";
import TimeBar, { type Zoom } from "./TimeBar";
import { drawGrid, useSize, type Grid as LineGrid, type GridLines, type View } from "./Waveform";

type NoteFile = { stem: string; run: string; start: number; engine?: string; notes: [number, number, number, number][] };
type EngineInfo = { id: string; name: string; stems: string[] | null; about: string; size_mb: number; ready: boolean };
type NotesMeta = {
  available: string[];
  engines: Record<string, string[]>; // stem -> engines that have notes for it
  chosen: Record<string, string>; // stem -> engine shown
  defaults?: Record<string, string>; // stem -> what "Find notes" uses now
  catalogue: EngineInfo[];
};
type Grid = { beats: number[]; downbeats: number[]; numbers: number[] };

const KEYS_WIDTH = 72; // px: the keyboard, left of the roll
const BLACK_W = 0.62; // black keys: this share of the keyboard's width (white keys run the full width)
const GOLD = "#e0a512"; // the chord being looked at (inspector)
const ROW_MIN = 3; // px per semitone (vertical zoom range)
const ROW_MAX = 48;
const SAVED = "cbl-stems.pianoRoll"; // vertical zoom, remembered in this browser

function loadSaved(): { rowPx: number; fit: boolean } {
  const d = { rowPx: 12, fit: true };
  try {
    const v = JSON.parse(localStorage.getItem(SAVED) ?? "{}");
    return { rowPx: Number(v.rowPx) || d.rowPx, fit: v.fit ?? d.fit };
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
  open: boolean; // the tab is on screen (nothing is drawn while it isn't)
  slug: string;
  jobs: Job[];
  stems: string[]; // what plays: the stems, or a split stem's parts
  view: View;
  position: number; // what you hear (run time)
  grid: Grid | null;
  lineGrid: LineGrid | null;
  lines: GridLines;
  setLines: (l: GridLines) => void;
  chords?: ChordSegment[]; // the chord strip's chords (run time, as shown after a key change)
  keyName: string | null; // as shown (after key change)
  transpose: number;
  showing: string; // "Showing bars 41 to 49"
  across: Zoom;
  zoomFit: () => void;
  zoomWindow: (start: number, end: number) => void; // show this stretch of time
  rowsHeight: number; // px: the bar numbers and chords above the roll
  timeRows: (selected: { start: number; end: number } | null, onChord: (t: number) => void) => ReactNode;
  onSeek: (t: number) => void;
  onTimeWheel: (e: WheelEvent, x: number, width: number) => void;
  onHearNotes?: (notes: number[][] | null) => void; // play these notes along with the song (null = stop)
  focus?: { stem: string; n: number } | null; // a track's piano-roll button: show this stem
};

// The piano roll tab: the notes of one or two stems, on the same time axis as the tracks.
export default function PianoRoll(props: Props) {
  const { open, slug, jobs, stems, view, position, grid, lineGrid, lines, chords, keyName, transpose, onSeek, onTimeWheel, onHearNotes, focus } = props;
  const theme = useTheme();
  const pitched = stems.filter((s) => s !== "drums");
  const pitchedKey = pitched.join(",");
  const [found, setFound] = useState<string[]>([]); // every stem or part with notes
  const [picked, setChosen] = useState<string[]>([]);
  // Only what the mixer shows now: a split stem's parts in its place.
  const available = useMemo(() => found.filter((s) => pitchedKey.split(",").includes(s)), [found, pitchedKey]);
  const chosen = useMemo(() => {
    const still = picked.filter((s) => pitchedKey.split(",").includes(s));
    if (still.length) return still;
    const first = ["piano", "bass", "vocals", "guitar", "other"].flatMap((k) => available.filter((s) => kindOf(s) === k))[0];
    const any = first ?? pitchedKey.split(",")[0];
    return any ? [any] : [];
  }, [picked, available, pitchedKey]);
  const [files, setFiles] = useState<Record<string, NoteFile>>({}); // key: "stem|engine"
  const [meta, setMeta] = useState<NotesMeta | null>(null);
  const [compareWith, setCompareWith] = useState<string | null>(null); // a second engine, outlined
  const [previous, setPrevious] = useState<Record<string, string>>({}); // stem -> the engine before (for A/B)
  const [pending, setPending] = useState<string | null>(null); // an engine picked that hasn't been run
  const [hear, setHear] = useState(false);
  const saved = useMemo(loadSaved, []);
  const [zoom, setZoom] = useState(saved.rowPx); // px per semitone when not fitting (may be fractional while wheeling)
  const [fit, setFit] = useState(saved.fit); // fit the notes' range into the panel height
  const scroller = useRef<HTMLDivElement>(null);
  const panelH = Math.max(120, useSize(scroller).h - props.rowsHeight);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  // The chord inspector: a stretch of time (a chord of the chord strip, or a beat) whose notes
  // are outlined on the roll, lit on the keyboard and named.
  const [inspect, setInspect] = useState<{ start: number; end: number; label: string | null } | null>(null);

  const load = useCallback(() => {
    request(`/api/songs/${encodeURIComponent(slug)}/notes`)
      .then((r) => r.json())
      .then((d: NotesMeta) => {
        setFound(d.available);
        setMeta(d);
        setFiles({});
      })
      .catch((e) => setError(String(e)));
  }, [slug]);
  useEffect(load, [load]);

  const job = jobs.find((j) => j.slug === slug && j.kind === "notes" && (j.state === "queued" || j.state === "running"));
  const doneCount = jobs.filter((j) => j.slug === slug && (j.kind === "notes" || j.kind === "split") && j.state === "done").length;
  useEffect(() => {
    if (doneCount) load();
  }, [doneCount, load]);

  /** The engine whose notes a stem shows: the song's choice if it has notes, else Basic Pitch's. */
  const engineOf = useCallback(
    (stem: string): string | null => {
      const found = meta?.engines[stem] ?? [];
      const want = meta?.chosen[stem];
      if (want && found.includes(want)) return want;
      if (found.includes("basic_pitch")) return "basic_pitch";
      return found[0] ?? null;
    },
    [meta],
  );
  const engineName = (id: string) => meta?.catalogue.find((e) => e.id === id)?.name ?? id;
  const primary = chosen[0] ?? null;
  // Stems whose notes are from before their default engine (e.g. Basic Pitch, before MuScriptor was the default),
  // when that engine can run here: one click finds them again with it.
  const upgrade = meta
    ? available.filter((s) => {
        const d = meta.defaults?.[s];
        return !!d && d !== "basic_pitch" && !meta.engines[s]?.includes(d) && !!meta.catalogue.find((c) => c.id === d)?.ready;
      })
    : [];
  const upgradeTo = upgrade.length && meta ? meta.defaults![upgrade[0]] : null;
  const compare = primary && compareWith && compareWith !== engineOf(primary) && meta?.engines[primary]?.includes(compareWith)
    ? compareWith
    : null;
  // What to fetch: each shown stem with its engine, plus the compared engine.
  const wanted: [string, string][] = chosen.flatMap((s) => (engineOf(s) ? [[s, engineOf(s)!] as [string, string]] : []));
  if (primary && compare) wanted.splice(1, wanted.length, [primary, compare]);
  const wantedKey = wanted.map(([s, e]) => `${s}|${e}`).join(",");

  useEffect(() => {
    for (const [stem, engine] of wanted) {
      const key = `${stem}|${engine}`;
      if (files[key]) continue;
      request(`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(stem)}?engine=${encodeURIComponent(engine)}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${stem}: ${r.status}`))))
        .then((d: NoteFile) => setFiles((f) => ({ ...f, [key]: d })))
        .catch((e) => setError(String(e)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantedKey, files, slug]);

  async function findNotes(which: string[] | null, engine?: string) {
    setError("");
    const r = await request("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slugs: [slug], kind: "notes", stems: which, engine: engine ?? null }),
    });
    if (!r.ok) setError((await r.json()).detail ?? "Couldn't start.");
  }

  // An engine that was picked and then run: show it as soon as its notes are there.
  useEffect(() => {
    if (primary && pending && meta?.engines[primary]?.includes(pending)) void pickEngine(primary, pending);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meta, pending, primary]);

  /** Show a stem's notes from another engine (saved for the song), or offer to run it. */
  async function pickEngine(stem: string, engine: string) {
    setError("");
    const current = engineOf(stem);
    if (!meta?.engines[stem]?.includes(engine)) {
      setPending(engine);
      return;
    }
    setPending(null);
    if (current && current !== engine) setPrevious((p) => ({ ...p, [stem]: current }));
    if (compareWith === engine) setCompareWith(current);
    setMeta((m) => (m ? { ...m, chosen: { ...m.chosen, [stem]: engine } } : m));
    const r = await request(`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(stem)}/engine`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ engine }),
    });
    if (!r.ok) setError((await r.json()).detail ?? "Couldn't save the choice.");
  }

  // A track's piano-roll button: show that stem.
  useEffect(() => {
    if (!focus) return;
    setInfo("");
    setPending(null);
    setChosen([focus.stem]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.n]);

  function toggle(stem: string, e: ReactMouseEvent) {
    setInfo("");
    setPending(null);
    setChosen(() => {
      const c = chosen; // (what's shown, which may be the default choice)
      if (c.includes(stem)) return c.length > 1 ? c.filter((s) => s !== stem) : c;
      // Shift/Cmd-click adds a second stem on top; a plain click shows just this one.
      if (e.shiftKey || e.metaKey || e.ctrlKey) return [...c, stem].slice(-2);
      return [stem];
    });
  }

  // --- what to draw ---------------------------------------------------------------------
  const flats = usesFlats(keyName);
  const layers = wanted
    .filter(([s, e]) => files[`${s}|${e}`])
    .map(([s, e], k) => ({
      stem: s,
      engine: e,
      notes: files[`${s}|${e}`].notes,
      colour: compare && k === 1 ? cssColour("--i") : stemColour(s), // (a compared engine: outlined in ink)
    }));
  const layerKey = layers.map((l) => `${l.stem}|${l.engine}|${l.notes.length}`).join();

  // Hear the notes: the first layer, played along in the key shown.
  const heard = open && hear && layers.length ? layers[0].notes : null;
  useEffect(() => {
    onHearNotes?.(heard);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [heard, onHearNotes]);
  useEffect(() => () => onHearNotes?.(null), [onHearNotes]);
  const [low, high] = useMemo(() => {
    let a = 127;
    let b = 0;
    for (const l of layers) for (const n of l.notes) {
      a = Math.min(a, n[2] + transpose);
      b = Math.max(b, n[2] + transpose);
    }
    if (a > b) return [48, 72];
    return [Math.max(0, a - 2), Math.min(127, b + 2)];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layerKey, transpose]);
  const rowPx = fit ? clamp(Math.floor(panelH / (high - low + 1)), ROW_MIN, ROW_MAX) : clamp(Math.round(zoom), ROW_MIN, ROW_MAX);
  // A few more keys above and below when there's room for them, so the roll fills the screen.
  const room = Math.max(0, Math.ceil(panelH / rowPx) - (high - low + 1));
  const lo = Math.max(0, low - Math.floor(room / 2));
  const hi = Math.min(127, high + Math.ceil(room / 2));
  const rows = hi - lo + 1;
  const height = rows * rowPx;
  useEffect(() => {
    try {
      localStorage.setItem(SAVED, JSON.stringify({ rowPx: Math.round(zoom), fit }));
    } catch {
      /* private mode etc.: just not remembered */
    }
  }, [zoom, fit]);

  // Vertical zoom keeps the pitch under the mouse (or the middle of the panel) where it is.
  // Zoom window: press the button, draw a box on the roll, and it fills the screen.
  const [drawing, setDrawing] = useState(false);
  const [box, setBox] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null); // px on the roll
  const [boxed, setBoxed] = useState(0); // counts boxes, so the roll scrolls there even at the same height
  function drawBox(e: ReactMouseEvent<HTMLDivElement>) {
    e.preventDefault();
    const el = e.currentTarget;
    const at = (ev: { clientX: number; clientY: number }) => {
      const r = el.getBoundingClientRect();
      return { x: clamp(ev.clientX - r.left, 0, r.width), y: clamp(ev.clientY - r.top, 0, r.height), w: r.width };
    };
    const a = at(e);
    const move = (ev: MouseEvent) => {
      const b = at(ev);
      setBox({ x0: Math.min(a.x, b.x), x1: Math.max(a.x, b.x), y0: Math.min(a.y, b.y), y1: Math.max(a.y, b.y) });
    };
    const up = (ev: MouseEvent) => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      setBox(null);
      const b = at(ev);
      const [w, h] = [Math.abs(b.x - a.x), Math.abs(b.y - a.y)];
      if (w < 8 || h < 8) return; // a click: still waiting for a box
      const time = (x: number) => view.start + (x / a.w) * span;
      props.zoomWindow(time(Math.min(a.x, b.x)), time(Math.max(a.x, b.x)));
      anchor.current = { pitch: hi + 1 - (a.y + b.y) / 2 / rowPx, y: panelH / 2 };
      setFit(false);
      setZoom(clamp(Math.floor(panelH / (h / rowPx)), ROW_MIN, ROW_MAX));
      setBoxed((n) => n + 1);
      setDrawing(false);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }
  useEffect(() => {
    if (!drawing) return;
    const fn = (e: KeyboardEvent) => e.key === "Escape" && setDrawing(false);
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [drawing]);

  const anchor = useRef<{ pitch: number; y: number } | null>(null);
  function zoomRows(next: number, clientY?: number) {
    const sc = scroller.current;
    if (sc) {
      const r = sc.getBoundingClientRect();
      const y = clientY === undefined ? panelH / 2 : clientY - r.top - props.rowsHeight;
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
  }, [rowPx, fit, hi, boxed]);
  const scale = useMemo(() => {
    if (!keyName) return null;
    const [tonic, mode] = keyName.split(" ");
    if (!(tonic in PC)) return null;
    return { tonic: PC[tonic], pcs: new Set((mode === "minor" ? MINOR : MAJOR).map((i) => (PC[tonic] + i) % 12)) };
  }, [keyName]);

  // What the inspected stretch holds: the notes, the note names (weighted by how long and
  // how loud they sound in it) and the chord they make.
  const inspected = useMemo(() => {
    if (!inspect) return null;
    const { start, end } = inspect;
    const len = Math.max(0.05, end - start);
    const weights = new Array(12).fill(0);
    const bassWeights = new Array(12).fill(0);
    const found: { s: number; e: number; pitch: number }[] = [];
    let lowest: number | null = null;
    for (const l of layers) {
      for (const [s, e, p, v] of l.notes) {
        const overlap = Math.min(e, end) - Math.max(s, start);
        if (overlap <= 0.03) continue;
        const pitch = p + transpose;
        const pc = ((pitch % 12) + 12) % 12;
        const w = (overlap / len) * (0.5 + 0.5 * v);
        weights[pc] += w;
        if (l.stem === "bass") bassWeights[pc] += w;
        found.push({ s, e, pitch });
        if (overlap >= 0.2 * Math.min(len, e - s) && (lowest === null || pitch < lowest)) lowest = pitch;
      }
    }
    // The five strongest note names, each at least 30% of the strongest: passing notes and
    // the clutter of note-finding left out (tuned on Falai: same root as the chord strip on
    // 31 of 40 chords, against 24 keeping everything above 12%).
    const top = Math.max(...weights);
    const strongest = [...weights.keys()].sort((i, j) => weights[j] - weights[i]).slice(0, 5);
    const kept = weights.map((w, pc) => (strongest.includes(pc) && w > 0 && w >= 0.3 * top ? w : 0));
    // The bass line says most about the root (it was right on every chord checked); without
    // the bass stem, the lowest note says a bit.
    const bassTop = Math.max(...bassWeights);
    const fromBassStem = bassTop > 0;
    let bassPc = fromBassStem ? bassWeights.indexOf(bassTop) : lowest !== null ? ((lowest % 12) + 12) % 12 : null;
    if (bassPc !== null && !kept[bassPc]) bassPc = null;
    const named: NamedChord | null = chordFromNotes(kept, bassPc, flats, fromBassStem ? 0.3 : 0.15);
    const notes = found.filter((n) => kept[((n.pitch % 12) + 12) % 12] > 0);
    return { notes, pitches: new Set(notes.map((n) => n.pitch)), named };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inspect, layerKey, transpose, flats]);

  /** The stretch to look at around time t: its chord in the chord strip, else its beat. */
  function inspectAt(t: number) {
    const seg = chords?.find((c) => c.chord !== "N" && c.start <= t && t < c.end);
    if (seg) return setInspect({ start: seg.start, end: seg.end, label: seg.chord });
    if (grid && grid.beats.length > 1) {
      let i = -1;
      for (let k = 0; k < grid.beats.length && grid.beats[k] <= t; k++) i = k;
      if (i >= 0) {
        const end = grid.beats[i + 1] ?? grid.beats[i] + (grid.beats[i] - grid.beats[i - 1]);
        return setInspect({ start: grid.beats[i], end, label: null });
      }
    }
    setInspect({ start: t - 0.25, end: t + 0.25, label: null });
  }
  useEffect(() => {
    if (!inspect) return;
    const fn = (e: KeyboardEvent) => e.key === "Escape" && setInspect(null);
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [inspect]);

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
    if (!c || !size.w || !open) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * dpr);
    c.height = Math.round(height * dpr);
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, size.w, height);
    const [row, inScale, tonic, octave] = ["--row", "--scale", "--tonic", "--gr2"].map(cssColour);
    for (let p = lo; p <= hi; p++) {
      const pc = ((p % 12) + 12) % 12;
      if (BLACK.has(pc)) {
        g.fillStyle = row;
        g.fillRect(0, yOf(p), size.w, rowPx);
      }
      if (scale?.pcs.has(pc)) {
        g.fillStyle = pc === scale.tonic ? tonic : inScale;
        g.fillRect(0, yOf(p), size.w, rowPx);
      }
      if (pc === 0) {
        // the line between B and C: one per octave, as on the keyboard
        g.fillStyle = octave;
        g.fillRect(0, yOf(p) + rowPx - 1, size.w, 1);
      }
    }
    const xOf = (t: number) => ((t - view.start) / span) * size.w;
    if (lineGrid) drawGrid(g, lineGrid, lines, view, size.w, height, 1);
    // Compare: the second engine's outlines go underneath, so where both engines agree the
    // filled note covers them and only the differences show.
    const order = compare ? [...layers.entries()].reverse() : [...layers.entries()];
    order.forEach(([k, l]) => {
      const colour = l.colour;
      for (const [s, e, p, v] of l.notes) {
        if (e < view.start || s > view.end) continue;
        const pitch = p + transpose;
        if (pitch < lo || pitch > hi) continue;
        const x = xOf(s);
        const w = Math.max(2, xOf(e) - x - 1);
        g.globalAlpha = 0.5 + 0.5 * Math.min(1, v * 1.4);
        g.fillStyle = colour;
        if (k === 0) {
          g.fillRect(x, yOf(pitch) + 1, w, rowPx - 2);
          if (theme === "light" && rowPx >= 6 && w >= 4) {
            g.globalAlpha *= 0.55; // an edge, so notes stay apart on the light background
            g.strokeStyle = "#16181a";
            g.lineWidth = 1;
            g.strokeRect(x + 0.5, yOf(pitch) + 1.5, w - 1, rowPx - 3);
          }
        } else {
          g.strokeStyle = colour; // the second stem (or engine): outlined, so both stay readable
          g.lineWidth = 1.5;
          g.strokeRect(x + 0.75, yOf(pitch) + 1.75, w - 1.5, rowPx - 3.5);
        }
      }
    });
    g.globalAlpha = 1;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, theme, size.w, height, view.start, span, lineGrid, lines, layerKey, transpose, lo, hi, rowPx, scale]);

  // Notes sounding now: lit on the roll and on the keyboard (every frame while playing).
  const sounding = useMemo(() => {
    const out: { pitch: number; stem: string; k: number; s: number; e: number }[] = [];
    if (!open) return out;
    layers.forEach((l, k) => {
      for (const [s, e, p] of l.notes) if (s <= position && position < e) out.push({ pitch: p + transpose, stem: l.stem, k, s, e });
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, position, layerKey, transpose]);

  useEffect(() => {
    const c = liveCanvas.current;
    if (!c || !size.w || !open) return;
    const dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(size.w * dpr) || c.height !== Math.round(height * dpr)) {
      c.width = Math.round(size.w * dpr);
      c.height = Math.round(height * dpr);
    }
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, size.w, height);
    const xOf = (t: number) => ((t - view.start) / span) * size.w;
    if (inspect && inspected) {
      const a = xOf(inspect.start);
      const b = xOf(inspect.end);
      g.fillStyle = "rgba(224,165,18,0.12)";
      g.fillRect(a, 0, b - a, height);
      g.fillStyle = "rgba(224,165,18,0.8)";
      g.fillRect(Math.round(a), 0, 1, height);
      g.fillRect(Math.round(b), 0, 1, height);
      g.strokeStyle = GOLD;
      g.lineWidth = 1.5;
      for (const n of inspected.notes) {
        const x = xOf(n.s);
        g.strokeRect(x + 0.75, yOf(n.pitch) + 0.75, Math.max(2, xOf(n.e) - x - 1.5), rowPx - 1.5);
      }
    }
    for (const n of sounding) {
      g.fillStyle = theme === "light" ? "rgba(22,24,26,0.8)" : "rgba(255,255,255,0.9)";
      g.fillRect(xOf(n.s), yOf(n.pitch) + 1, Math.max(2, xOf(n.e) - xOf(n.s) - 1), rowPx - 2);
    }
    if (position >= view.start && position <= view.end) {
      g.fillStyle = cssColour("--ph");
      g.fillRect(Math.round(xOf(position)), 0, 2, height);
    }
    // keyboard
    const kc = keysCanvas.current;
    if (!kc) return;
    const KW = KEYS_WIDTH;
    if (kc.width !== Math.round(KW * dpr) || kc.height !== Math.round(height * dpr)) {
      kc.width = Math.round(KW * dpr);
      kc.height = Math.round(height * dpr);
    }
    const kg = kc.getContext("2d")!;
    kg.setTransform(dpr, 0, 0, dpr, 0, 0);
    kg.clearRect(0, 0, KW, height);
    const lit = new Map(sounding.map((n) => [n.pitch, n.stem]));
    const keyColour = (p: number, normal: string) => {
      const on = lit.get(p);
      if (on) return stemColour(on);
      if (inspected?.pitches.has(p)) return GOLD;
      return normal;
    };
    const isBlack = (p: number) => BLACK.has(((p % 12) + 12) % 12);
    // White keys, drawn like a real piano: each runs the full width and reaches halfway into
    // the black keys' rows next to it (E-F and B-C meet at a row edge: no black key between).
    for (let p = lo; p <= hi; p++) {
      if (isBlack(p)) continue;
      const top = isBlack(p + 1) ? yOf(p + 1) + rowPx / 2 : yOf(p);
      const bottom = isBlack(p - 1) ? yOf(p - 1) + rowPx / 2 : yOf(p) + rowPx;
      const y0 = Math.max(0, top);
      const y1 = Math.min(height, bottom);
      kg.fillStyle = keyColour(p, "#fff");
      kg.fillRect(0, y0, KEYS_WIDTH, y1 - y0);
      kg.fillStyle = "#a9adb0"; // the gap to the key below
      kg.fillRect(0, Math.round(y1) - 1, KEYS_WIDTH, 1);
    }
    // Black keys on top: shorter, so they stop well before the roll.
    for (let p = lo; p <= hi; p++) {
      if (!isBlack(p)) continue;
      const y = yOf(p);
      kg.fillStyle = keyColour(p, "#16181c");
      kg.fillRect(0, y + 0.5, KEYS_WIDTH * BLACK_W, Math.max(1, rowPx - 1));
      if (!lit.get(p) && !inspected?.pitches.has(p) && rowPx >= 6) {
        kg.fillStyle = "rgba(255,255,255,0.14)"; // a little shine, so the key reads as raised
        kg.fillRect(KEYS_WIDTH * BLACK_W - 3, y + 1.5, 2, Math.max(1, rowPx - 3));
      }
    }
    kg.font = "11px Archivo, sans-serif";
    kg.textBaseline = "middle";
    for (let p = lo; p <= hi; p++) {
      const pc = ((p % 12) + 12) % 12;
      const y = yOf(p);
      const named = lit.get(p) || inspected?.pitches.has(p);
      if (pc === 0 && !named) {
        kg.textAlign = "right";
        kg.fillStyle = "#42464a";
        kg.fillText(noteName(p, flats), KEYS_WIDTH - 5, clamp(y + rowPx / 2, 6, height - 6));
      }
      // the name on a lit key (when the rows are tall enough to read it)
      if (named && rowPx >= 9) {
        kg.textAlign = "right";
        kg.fillStyle = "#111";
        kg.fillText(noteName(p, flats), KEYS_WIDTH - 4, y + rowPx / 2);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, theme, sounding, position, size.w, height, view.start, span, lo, hi, rowPx, flats, inspect, inspected]);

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

  // A click on the roll looks at the chord there (its notes outlined and lit, and named),
  // and moves the playhead; on a note it also says which note it is.
  function onClick(e: ReactMouseEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const t = view.start + ((e.clientX - r.left) / r.width) * span;
    const pitch = hi - Math.floor((e.clientY - r.top) / rowPx);
    inspectAt(t);
    // a note under the mouse? (newest layer first)
    for (const l of [...layers].reverse()) {
      const hit = l.notes.find(([s, en, p]) => p + transpose === pitch && s - 0.02 <= t && t <= en + 0.02);
      if (hit) {
        const where = grid ? barBeat(grid, hit[0]) : "";
        setInfo(`${noteName(pitch, flats)} · ${fullName(l.stem)} · ${formatTime(hit[0], true)}${where ? ` · ${where}` : ""} · ${((hit[1] - hit[0]) * 1000).toFixed(0)} ms`);
        onSeek(hit[0]);
        return;
      }
    }
    setInfo("");
    onSeek(t);
  }

  const missing = pitched.filter((s) => !available.includes(s));
  const engineChoices = primary && meta ? meta.catalogue.filter((c) => c.stems === null || c.stems.includes(kindOf(primary))) : [];
  const engineShown = primary ? (pending ?? engineOf(primary) ?? meta?.defaults?.[primary] ?? "basic_pitch") : "";
  const others = primary ? (meta?.engines[primary] ?? []).filter((e) => e !== engineOf(primary)) : [];
  const tall: Zoom = {
    value: fit ? 0 : clamp((rowPx - ROW_MIN) / (ROW_MAX - ROW_MIN), 0, 1),
    set: (x) => zoomRows(ROW_MIN + x * (ROW_MAX - ROW_MIN)),
    less: () => zoomRows(rowPx - 2),
    more: () => zoomRows(rowPx + 2),
  };

  return (
    <>
      <div className="tools">
        <div className="set">
        {pitched.map((s) => (
          <button
            key={s}
            className={`chip ${chosen.includes(s) ? "picked" : ""} ${available.includes(s) ? "" : "none"}`}
            style={{ "--c": stemColour(s) } as CSSProperties}
            aria-pressed={chosen.includes(s)}
            onClick={(e) => toggle(s, e)}
            title={available.includes(s) ? "Show these notes (Shift + click: on top of the ones shown)" : "Notes not found yet"}
          >
            <span className="name">{shortName(s)}</span>
          </button>
        ))}
        </div>
        <div className="set right">
        {!WEB && (
          <>
        <label title="How these notes are found (kept for this song; MIDI, scores and the 'Original + notes' chords use it too)">
          Notes from
          <select value={engineShown} disabled={!primary || !meta || !!job} onChange={(e) => primary && void pickEngine(primary, e.target.value)}>
            {engineChoices.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {primary && meta?.engines[primary]?.includes(c.id) ? "" : ", not run yet"}
              </option>
            ))}
          </select>
        </label>
        {primary && !pending && previous[primary] && previous[primary] !== engineOf(primary) && meta?.engines[primary]?.includes(previous[primary]) && (
          <button title={`Swap with ${engineName(previous[primary])}, at the same spot`} onClick={() => void pickEngine(primary, previous[primary])}>
            A/B
          </button>
        )}
        {upgradeTo ? (
          <button
            className="primary"
            disabled={!!job}
            onClick={() => void findNotes(upgrade)}
            title={`Found before ${engineName(upgradeTo)} was the default: ${upgrade.map(fullName).join(", ")}. The old notes are kept.`}
          >
            Find with {engineName(upgradeTo)}
          </button>
        ) : (
          <button
            className="ghost"
            disabled={!!job || !primary || !available.includes(primary)}
            onClick={() => primary && void findNotes([primary], engineOf(primary) ?? undefined)}
            title="Find these notes again with the same engine"
          >
            Find again
          </button>
        )}
          </>
        )}
        <button
          className={hear ? "on" : ""}
          aria-pressed={hear}
          disabled={!layers.length}
          onClick={() => setHear((h) => !h)}
          title="A simple piano sound plays these notes along with the song. Solo or mute the stem to compare."
        >
          Hear notes
        </button>
        {!WEB && (
        <select
          value={compare ?? ""}
          disabled={!others.length}
          aria-label="Compare with another engine"
          onChange={(e) => setCompareWith(e.target.value || null)}
          title={others.length ? "Outline another engine's notes on top, to see where they differ" : "Find these notes with another engine first, then compare them here"}
        >
          <option value="">Compare</option>
          {others.map((e) => (
            <option key={e} value={e}>
              With {engineName(e)}
            </option>
          ))}
        </select>
        )}
        {chosen
          .filter((s) => available.includes(s))
          .map((s) => (
            <FileLink
              key={s}
              url={`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(s)}.mid?transpose=${transpose}&engine=${encodeURIComponent(engineOf(s) ?? "basic_pitch")}`}
              title={`MIDI file of the ${fullName(s)} notes${transpose ? ", in the changed key" : ""}`}
            >
              MIDI{chosen.length > 1 ? ` ${fullName(s)}` : ""}
            </FileLink>
          ))}
        </div>
      </div>

      <TimeBar
        lines={lines}
        setLines={props.setLines}
        hasBeats={!!grid}
        showing={props.showing}
        across={props.across}
        tall={tall}
        onFit={() => {
          props.zoomFit();
          setFit(true);
          setDrawing(false);
        }}
        drawZoom={{ on: drawing, toggle: () => setDrawing((d) => !d) }}
      >
        {inspect && inspected ? (
          <span className="pr-chord" title="The notes shown in the marked stretch (Esc to close)">
            {inspect.label && (
              <>
                <span className="muted">Chord</span> <strong>{inspect.label}</strong> <span className="muted">Notes</span>
              </>
            )}
            {inspected.named ? (
              <>
                <strong>{inspected.named.name}</strong>
                <span className="muted">
                  {inspected.named.tones.join(" ")}
                  {inspected.named.extras.length > 0 && ` + ${inspected.named.extras.join(" ")}`}
                </span>
              </>
            ) : (
              <span className="muted">none here</span>
            )}
            <button className="sq ghost" title="Close (Esc)" aria-label="Close" onClick={() => setInspect(null)}>
              ×
            </button>
          </span>
        ) : (
          layers[0] && (
            <span>
              {layers[0].notes.length} notes{compare && layers[1] ? `, ${engineName(compare)} ${layers[1].notes.length}` : ""}
            </span>
          )
        )}
        {info && <span className="pr-info">{info}</span>}
        {error && <span className="error-text">{error}</span>}
      </TimeBar>

      <div className="roll-area" style={{ "--controls": `${KEYS_WIDTH}px`, "--rows": `${props.rowsHeight}px` } as CSSProperties}>
        <div className="timeline" ref={scroller}>
          <div className="timeline-inner">
            {props.timeRows(inspect, (t) => inspectAt(t + 0.001))}
            <div className="pr-body" style={{ height }}>
              <div className="pr-side">
                <canvas ref={keysCanvas} style={{ width: KEYS_WIDTH, height }} />
              </div>
              <div className={`pr-roll ${drawing ? "drawing" : ""}`} ref={rollBox} onMouseDown={drawing ? drawBox : onClick}>
                <canvas ref={staticCanvas} style={{ width: "100%", height }} />
                <canvas ref={liveCanvas} style={{ width: "100%", height }} className="pr-live" />
                {box && <div className="zoom-box" style={{ left: box.x0, top: box.y0, width: box.x1 - box.x0, height: box.y1 - box.y0 }} />}
              </div>
            </div>
          </div>
        </div>
        {primary && meta && !available.includes(primary) && !pending && (
          <div className="roll-over">
            <div className="centre">
              <p>
                {WEB
                  ? `This song came without notes for the ${fullName(primary)}.`
                  : job
                  ? "Finding the notes…"
                  : `The ${fullName(primary)} notes aren't found yet. It takes from a few seconds to a few minutes, depending on what finds them.`}
              </p>
              {!job && !WEB && (
                <div className="row">
                  <button className="primary" onClick={() => void findNotes([primary])}>
                    Find the {fullName(primary)} notes
                  </button>
                  {missing.length > 1 && (
                    <button onClick={() => void findNotes(missing)} title={missing.map(fullName).join(", ")}>
                      Find all {missing.length} missing
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      {primary && meta && pending && !job &&
          (() => {
            const e = meta.catalogue.find((c) => c.id === pending);
            return (
              <div className="pop">
                <p>
                  {e?.about}
                  {e && !e.ready && e.size_mb ? ` Downloads ${e.size_mb} MB the first time.` : ""}
                </p>
                <div className="row">
                  <button className="primary" onClick={() => void findNotes([primary], pending)}>
                    Find the {fullName(primary)} notes with {engineName(pending)}
                  </button>
                  <button onClick={() => setPending(null)}>Cancel</button>
                </div>
              </div>
            );
          })()}
      </div>
    </>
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
