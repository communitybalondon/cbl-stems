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
import { fullName, kindOf } from "./tracks";
import { chordFromNotes, usesFlats, type NamedChord } from "./music";
import { ChordStrip } from "./Ruler";
import { usePanel } from "./panels";
import { JobProgress } from "./SeparateDialog";
import { useSize, type View } from "./Waveform";

type NoteFile = { stem: string; run: string; start: number; engine?: string; notes: [number, number, number, number][] };
type EngineInfo = { id: string; name: string; stems: string[] | null; about: string; size_mb: number; ready: boolean };
type NotesMeta = {
  available: string[];
  engines: Record<string, string[]>; // stem -> engines that have notes for it
  chosen: Record<string, string>; // stem -> engine shown
  defaults?: Record<string, string>; // stem -> what "Find notes" uses now
  catalogue: EngineInfo[];
};
const COMPARE_COLOUR = "#f2f4f8"; // the second engine, outlined (compare)
type Grid = { beats: number[]; downbeats: number[]; numbers: number[] };

const KEYS_WIDTH = 92; // px: the keyboard, at the right edge of the left column
const BLACK_W = 0.6; // black keys: this share of the keyboard's width (white keys run the full width)
const LABEL_W = 34; // px: octave names (C2, C3...) to the left of the keys, readable at any zoom
const GOLD = "#f5b942"; // the chord being looked at (inspector)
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
  chords?: ChordSegment[]; // the chord strip's chords (run time, as shown after a key change)
  keyName: string | null; // as shown (after key change)
  transpose: number;
  controlsWidth: number;
  onSeek: (t: number) => void;
  onTimeWheel: (e: WheelEvent, x: number, width: number) => void;
  onHearNotes?: (notes: number[][] | null) => void; // play these notes along with the song (null = stop)
  chordsControl?: ReactNode; // the chord finder, at the left of the chord row
  focus?: { stem: string; n: number } | null; // a stem lane's 🎹 button: show this stem and scroll here
};

// The piano roll: the notes of one or two stems, on the same time axis as the lanes above.
export default function PianoRoll(props: Props) {
  const { slug, jobs, stems, view, position, grid, chords, keyName, transpose, controlsWidth, onSeek, onTimeWheel, onHearNotes } =
    props;
  const { chordsControl, focus } = props;
  const [open, toggleOpen, setOpen] = usePanel("pianoRoll");
  const section = useRef<HTMLElement>(null);
  const pitched = stems.filter((s) => s !== "drums");
  const pitchedKey = pitched.join(",");
  const [found, setFound] = useState<string[]>([]); // every stem or part with notes
  const [picked, setChosen] = useState<string[]>([]);
  // Only what the mixer shows now: a split stem's parts in its place.
  const available = useMemo(() => found.filter((s) => pitchedKey.split(",").includes(s)), [found, pitchedKey]);
  const chosen = useMemo(() => {
    const still = picked.filter((s) => available.includes(s));
    if (still.length) return still;
    const first = ["piano", "bass", "vocals", "guitar", "other"].flatMap((k) => available.filter((s) => kindOf(s) === k))[0];
    return first ? [first] : [];
  }, [picked, available]);
  const [files, setFiles] = useState<Record<string, NoteFile>>({}); // key: "stem|engine"
  const [meta, setMeta] = useState<NotesMeta | null>(null);
  const [compareWith, setCompareWith] = useState<string | null>(null); // a second engine, outlined
  const [previous, setPrevious] = useState<Record<string, string>>({}); // stem -> the engine before (for A/B)
  const [pending, setPending] = useState<string | null>(null); // an engine picked that hasn't been run
  const [hear, setHear] = useState(false);
  const saved = useMemo(loadSaved, []);
  const [zoom, setZoom] = useState(saved.rowPx); // px per semitone when not fitting (may be fractional while wheeling)
  const [fit, setFit] = useState(saved.fit); // fit the notes' range into the panel height
  const [panelH, setPanelH] = useState(saved.panelH);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  // The chord inspector: a stretch of time (a chord of the chord strip, or a beat) whose notes
  // are outlined on the roll, lit on the keyboard and named.
  const [inspect, setInspect] = useState<{ start: number; end: number; label: string | null } | null>(null);

  const load = useCallback(() => {
    fetch(`/api/songs/${encodeURIComponent(slug)}/notes`)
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
  const failed = [...jobs].reverse().find((j) => j.slug === slug && j.kind === "notes" && j.state === "failed");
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
      fetch(`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(stem)}?engine=${encodeURIComponent(engine)}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${stem}: ${r.status}`))))
        .then((d: NoteFile) => setFiles((f) => ({ ...f, [key]: d })))
        .catch((e) => setError(String(e)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantedKey, files, slug]);

  async function findNotes(which: string[] | null, engine?: string) {
    setError("");
    const r = await fetch("/api/jobs", {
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
    const r = await fetch(`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(stem)}/engine`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ engine }),
    });
    if (!r.ok) setError((await r.json()).detail ?? "Couldn't save the choice.");
  }

  // A stem lane's 🎹 button: show that stem (if its notes are found) and bring the piano roll into view.
  useEffect(() => {
    if (!focus) return;
    setOpen(true);
    setInfo("");
    if (available.includes(focus.stem)) setChosen([focus.stem]);
    else setInfo(`No ${fullName(focus.stem)} notes yet: press Find notes.`);
    section.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.n]);

  /** The engine menu on a stem's button: shows that stem with the chosen engine. */
  function chipEngine(stem: string, engine: string) {
    setInfo("");
    setChosen(chosen[0] === stem ? chosen : [stem]);
    if (stem !== primary) setPending(null);
    void pickEngine(stem, engine);
  }

  function toggle(stem: string, e: ReactMouseEvent) {
    setInfo("");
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
      colour: compare && k === 1 ? COMPARE_COLOUR : stemColour(s),
    }));
  const layerKey = layers.map((l) => `${l.stem}|${l.engine}|${l.notes.length}`).join();

  // Hear the notes: the first layer, played along in the key shown.
  const heard = open && hear && layers.length ? layers[0].notes : null;
  useEffect(() => {
    onHearNotes?.(heard);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [heard, onHearNotes]);
  useEffect(() => () => onHearNotes?.(null), [onHearNotes]);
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
  }, [layerKey, transpose]);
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
        // the line between B and C: one per octave, as on the keyboard
        g.fillStyle = "rgba(255,255,255,0.16)";
        g.fillRect(0, yOf(p) + rowPx - 1, size.w, 1);
      } else if (pc === 5) {
        g.fillStyle = "rgba(255,255,255,0.05)"; // between E and F (no black key there)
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
        g.globalAlpha = 0.45 + 0.55 * Math.min(1, v * 1.4);
        g.fillStyle = colour;
        if (k === 0) g.fillRect(x, yOf(pitch) + 1, w, rowPx - 2);
        else {
          g.strokeStyle = colour; // the second stem (or engine): outlined, so both stay readable
          g.lineWidth = 1.5;
          g.strokeRect(x + 0.75, yOf(pitch) + 1.75, w - 1.5, rowPx - 3.5);
        }
      }
    });
    g.globalAlpha = 1;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size.w, height, view.start, span, grid, layerKey, transpose, lo, hi, rowPx, scale]);

  // Notes sounding now: lit on the roll and on the keyboard (every frame while playing).
  const sounding = useMemo(() => {
    const out: { pitch: number; stem: string; k: number; s: number; e: number }[] = [];
    layers.forEach((l, k) => {
      for (const [s, e, p] of l.notes) if (s <= position && position < e) out.push({ pitch: p + transpose, stem: l.stem, k, s, e });
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [position, layerKey, transpose]);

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
    if (inspect && inspected) {
      const a = xOf(inspect.start);
      const b = xOf(inspect.end);
      g.fillStyle = "rgba(245,185,66,0.07)";
      g.fillRect(a, 0, b - a, height);
      g.fillStyle = "rgba(245,185,66,0.6)";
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
      kg.fillStyle = keyColour(p, "#e3e5ea");
      kg.fillRect(LABEL_W, y0, KEYS_WIDTH, y1 - y0);
      kg.fillStyle = "#8d929c"; // the gap to the key below
      kg.fillRect(LABEL_W, Math.round(y1) - 1, KEYS_WIDTH, 1);
    }
    // Black keys on top: shorter, so they stop well before the roll.
    for (let p = lo; p <= hi; p++) {
      if (!isBlack(p)) continue;
      const y = yOf(p);
      kg.fillStyle = keyColour(p, "#16181c");
      kg.fillRect(LABEL_W, y + 0.5, KEYS_WIDTH * BLACK_W, Math.max(1, rowPx - 1));
      if (!lit.get(p) && !inspected?.pitches.has(p) && rowPx >= 6) {
        kg.fillStyle = "rgba(255,255,255,0.12)"; // a little shine, so the key reads as raised
        kg.fillRect(LABEL_W + KEYS_WIDTH * BLACK_W - 3, y + 1.5, 2, Math.max(1, rowPx - 3));
      }
    }
    kg.font = "10px -apple-system, sans-serif";
    kg.textBaseline = "middle";
    for (let p = lo; p <= hi; p++) {
      const pc = ((p % 12) + 12) % 12;
      const y = yOf(p);
      const named = lit.get(p) || inspected?.pitches.has(p);
      if (pc === 0) {
        kg.textAlign = "right";
        kg.fillStyle = "#8a8f9a";
        kg.fillText(noteName(p, flats), LABEL_W - 5, clamp(y + rowPx / 2, 6, height - 6));
      }
      // the name on a lit key (when the rows are tall enough to read it)
      if (named && rowPx >= 9) {
        kg.textAlign = "right";
        kg.fillStyle = "#111";
        kg.fillText(noteName(p, flats), LABEL_W + KEYS_WIDTH - 4, y + rowPx / 2);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sounding, position, size.w, height, view.start, span, lo, hi, rowPx, flats, inspect, inspected]);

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

  return (
    <section className={`piano-roll ${open ? "" : "collapsed"}`} ref={section}>
      <div className="pr-head" style={{ gridTemplateColumns: `${controlsWidth}px 1fr` }}>
        <div className="pr-title">
          <h2>
            <button className="panel-toggle" onClick={toggleOpen} title={open ? "Fold up the piano roll" : "Show the piano roll"}>
              {open ? "▾" : "▸"} Piano roll
            </button>
          </h2>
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
          {pitched.map((s) => {
            const has = available.includes(s);
            const on = chosen.includes(s);
            const options = meta ? meta.catalogue.filter((c) => c.stems === null || c.stems.includes(kindOf(s))) : [];
            const shown = s === primary && pending ? pending : engineOf(s);
            return (
              <span
                key={s}
                className={`stem-chip-group ${on ? "on" : ""} ${has ? "" : "none"}`}
                style={{ "--c": stemColour(s) } as CSSProperties}
              >
                <button
                  className="stem-chip-name"
                  disabled={!has}
                  onClick={(e) => toggle(s, e)}
                  title={has ? "Show this stem (Shift-click: show it on top of the current one)" : "Notes not found yet: press Find notes"}
                >
                  {fullName(s)}
                </button>
                {has && options.length > 1 && (
                  <select
                    className="chip-engine"
                    value={shown ?? ""}
                    onChange={(e) => chipEngine(s, e.target.value)}
                    title={`How the ${fullName(s)} notes are found (saved for this song; MIDI export and the 'Original + notes' chords use it too)`}
                  >
                    {options.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                        {meta?.engines[s]?.includes(c.id) ? "" : " · not run yet"}
                      </option>
                    ))}
                  </select>
                )}
              </span>
            );
          })}
          {primary && meta && !pending && previous[primary] && previous[primary] !== engineOf(primary) && meta.engines[primary]?.includes(previous[primary]) && (
            <button
              className="small"
              title="A/B: swap back and forth between the two engines (same view, same spot)"
              onClick={() => void pickEngine(primary, previous[primary])}
            >
              ⇄ {engineName(previous[primary])}
            </button>
          )}
          {primary && meta && !pending && (meta.engines[primary]?.length ?? 0) > 1 && (
            <label className="small-text pr-compare" title="Draw a second engine's notes outlined on top, to see where they differ">
              Compare
              <select value={compare ?? ""} onChange={(e) => setCompareWith(e.target.value || null)}>
                <option value="">—</option>
                {meta.engines[primary]
                  .filter((e) => e !== engineOf(primary))
                  .map((e) => (
                    <option key={e} value={e}>
                      {engineName(e)} (outlined)
                    </option>
                  ))}
              </select>
            </label>
          )}
          {layers.length > 0 && (
            <button
              className={`toggle-btn small ${hear ? "on" : ""}`}
              onClick={() => setHear((h) => !h)}
              title="Hear the notes: a simple piano sound plays the shown notes along with the song. Solo or mute the stem to compare."
            >
              ♪ Hear notes
            </button>
          )}
          {layers[0] && (
            <span className="muted small-text">
              {layers[0].notes.length} notes{compare && layers[1] ? ` · ${engineName(compare)}: ${layers[1].notes.length}` : ""}
            </span>
          )}
          <div className="spacer" />
          {inspect && inspected && (
            <span className="pr-chord" title="The notes of the shown stems in the marked stretch (Esc to close)">
              {inspect.label && (
                <>
                  <span className="muted">Chord strip</span> <strong>{inspect.label}</strong>
                  <span className="muted"> · </span>
                </>
              )}
              <span className="muted">Notes</span>{" "}
              {inspected.named ? (
                <>
                  <strong className="gold">{inspected.named.name}</strong>{" "}
                  <span className="muted">({inspected.named.tones.join(" ")})</span>
                  {inspected.named.extras.length > 0 && (
                    <span className="muted small-text" title="Also played, not in that chord shape">
                      {" "}
                      + {inspected.named.extras.join(" ")}
                    </span>
                  )}
                </>
              ) : (
                <span className="muted">none in the shown stems</span>
              )}
              <button className="zb" title="Close (Esc)" onClick={() => setInspect(null)}>
                ✕
              </button>
            </span>
          )}
          {info && <span className="pr-info">{info}</span>}
          {upgradeTo && !job && (
            <button
              className="small primary"
              onClick={() => findNotes(upgrade)}
              title={`These notes were found before ${engineName(upgradeTo)} was the default. Find them again with it (the old ones stay in each stem's menu).`}
            >
              Find with {engineName(upgradeTo)} ({upgrade.map(fullName).join(", ")})
            </button>
          )}
          {missing.length > 0 && !job && (
            <button className={available.length ? "small" : "small primary"} onClick={() => findNotes(missing)}>
              Find notes{available.length ? ` (${missing.map(fullName).join(", ")})` : ""}
            </button>
          )}
          {chosen.map((s) => (
            <a
              key={s}
              className="button small"
              href={`/api/songs/${encodeURIComponent(slug)}/notes/${encodeURIComponent(s)}.mid?transpose=${transpose}&engine=${encodeURIComponent(engineOf(s) ?? "basic_pitch")}`}
              title={`MIDI file of the ${fullName(s)} notes${transpose ? ", in the changed key" : ""}`}
            >
              MIDI {fullName(s)}
            </a>
          ))}
          {available.length > 0 && !job && (
            <button
              className="small ghost"
              onClick={() => primary && findNotes([primary], engineOf(primary) ?? undefined)}
              title="Find the shown stem's notes again with the same engine"
            >
              Find again
            </button>
          )}
        </div>
      </div>
      {primary && meta && pending &&
        (() => {
          const e = meta.catalogue.find((c) => c.id === pending);
          return (
            <div className="pr-pending">
              <button className="small primary" disabled={!!job} onClick={() => void findNotes([primary], pending)}>
                Find the {fullName(primary)} notes with {engineName(pending)}
              </button>
              <span className="muted small-text">
                {e?.about}
                {e && !e.ready && e.size_mb ? ` Downloads ${e.size_mb} MB the first time.` : ""}
              </span>
              <button className="small ghost" onClick={() => setPending(null)}>
                Cancel
              </button>
            </div>
          );
        })()}
      {job && <JobProgress job={job} showTitle={false} />}
      {failed && !job && <div className="error-text">Finding notes failed: {failed.error}</div>}
      {error && <div className="error-text">{error}</div>}
      {available.length === 0 && !job && (
        <p className="muted small-text pr-empty">
          Find the notes each stem plays, to learn parts. Bass and vocals are shown one note at a time; piano, guitar and other
          with their chords. Takes a few seconds per stem.
        </p>
      )}
      {layers.length > 0 && chords && chords.length > 0 && (
        <div className="pr-chords" style={{ gridTemplateColumns: `${controlsWidth}px 1fr` }}>
          <div className="pr-chords-label muted small-text" title="Click a chord in the strip to see its notes">
            {chordsControl ?? "Chords · click one for its notes"}
          </div>
          <ChordStrip
            segments={chords}
            view={view}
            position={position}
            selected={inspect}
            onSeek={(t) => {
              inspectAt(t + 0.001);
              onSeek(t);
            }}
          />
        </div>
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
