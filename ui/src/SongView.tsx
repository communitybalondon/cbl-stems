import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Dispatch,
  type MutableRefObject,
  type ReactNode,
  type SetStateAction,
} from "react";
import {
  api,
  defaultPractice,
  defaultStemSettings,
  formatDuration,
  formatTime,
  stemColour,
  CHORD_ENGINES,
  type Analysis,
  type EngineInfo,
  type Job,
  type Mixer,
  type PracticeSettings,
  type Run,
  type Song,
  type StemSettings,
} from "./api";
import CifraPanel from "./CifraPanel";
import ScorePanel, { hasScore } from "./ScorePanel";
import { useSaved } from "./panels";
import Header from "./Header";
import { RollIcon, ScoreIcon } from "./Icons";
import { WEB } from "./request";
import { webAudio } from "./web";
import Practice, { MAX_SPEED, MIN_SPEED } from "./Practice";
import TimeBar, { type Zoom } from "./TimeBar";
import Transport, { Overview } from "./Transport";
import ExportDialog from "./ExportDialog";
import PianoRoll from "./PianoRoll";
import { Player, computePeaks, computeSumPeaks, dbToGain, type Loop } from "./player";
import { ChordStrip, Ruler } from "./Ruler";
import SeparateDialog, { JobProgress } from "./SeparateDialog";
import FindNotesDialog from "./FindNotesDialog";
import SplitDialog from "./SplitDialog";
import { GROUPS, audibleTracks, fullName, groupOf, playingTracks, shortName, shownGroups, shownRows, undoDb, type Group } from "./tracks";
import { activeJob, INACTIVE_EVENT } from "./useJobs";
import Waveform, { useSize, type Grid, type GridLines, type View } from "./Waveform";
import { transposeChord, transposeKey, usesFlats } from "./music";

const HEAD_WIDTH = 322; // px: the mixer strip on the left of each track
const LANE_MIN = 60; // px: track heights (the vertical zoom)
const LANE_MAX = 320;
const MIN_VIEW_SECONDS = 3; // the most you can zoom in
const ZOOM_STEP = 2;

export type Tab = "stems" | "roll" | "scores" | "chords";
const TABS: [Tab, string][] = [
  ["stems", "Stems"],
  ["roll", "Piano roll"],
  ["scores", "Scores"],
  ["chords", "Chords"],
];

type Props = { slug: string; info: EngineInfo | null; jobs: Job[] };

/** Where you were, carried over when switching separation (A/B): times are song times. */
type Handoff = { songTime: number; playing: boolean; view: View | null };

// Decoded stems (and their waveform peaks) of the last two separations played, so that
// A/B switching between two models is instant after the first time.
const KEEP_RUNS = 2;
const decoded = new Map<string, { buffer: AudioBuffer; peaks: Float32Array }>();
const decodedRuns: string[] = [];
function remember(runKey: string, stem: string, buffer: AudioBuffer, peaks: Float32Array) {
  const i = decodedRuns.indexOf(runKey);
  if (i >= 0) decodedRuns.splice(i, 1);
  decodedRuns.push(runKey);
  while (decodedRuns.length > KEEP_RUNS) {
    const old = decodedRuns.shift()!;
    for (const k of [...decoded.keys()]) if (k.startsWith(old + "|")) decoded.delete(k);
  }
  decoded.set(`${runKey}|${stem}`, { buffer, peaks });
}

/** Free the tracks of this separation that aren't playing now (a stem just split, or its parts). */
function forgetOthers(runKey: string, keep: string[]) {
  for (const k of [...decoded.keys()]) if (k.startsWith(runKey + "|") && !keep.includes(k.slice(runKey.length + 1))) decoded.delete(k);
}
const groupPeaks = new Map<string, Float32Array>(); // waveforms of split groups (small, so all are kept)

export default function SongView({ slug, info, jobs }: Props) {
  const [song, setSong] = useState<Song | null>(null);
  const [error, setError] = useState("");
  const [runName, setRunName] = useState<string | null>(null);
  const [mixer, setMixer] = useState<Mixer>({ master_db: 0, stems: {} });
  const [practice, setPractice] = useState<PracticeSettings>(defaultPractice());
  const [separateOpen, setSeparateOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [tab, setTab] = useSaved<Tab>("tab", "stems");
  const [prevRun, setPrevRun] = useState<string | null>(null); // for A/B
  const live = useRef<Handoff | null>(null); // kept up to date by the player
  const handoff = useRef<Handoff | null>(null); // read by the next player after a switch

  const reload = useCallback(
    (keepSettings = false) => {
      api
        .song(slug)
        .then((s) => {
          setSong(s);
          setRunName(s.run);
          if (!keepSettings) {
            setMixer({ master_db: 0, stems: {}, ...(s.project?.mixer ?? {}) });
            setPractice({ ...defaultPractice(), ...(s.project?.ui ?? {}) });
          }
        })
        .catch((e) => setError(String(e.message ?? e)));
    },
    [slug],
  );
  useEffect(() => reload(), [reload]);

  // A job for this song just finished (new stems or a new analysis): reload, keeping the mixer as it is.
  const doneForSong = jobs.filter((j) => j.slug === slug && j.state === "done").length;
  useEffect(() => {
    if (doneForSong) reload(true);
  }, [doneForSong, reload]);

  // A split just finished here: show its parts (the engine saved the same in the song's settings).
  const openedAt = useRef(Date.now());
  const splitsSeen = useRef(new Set<number>());
  useEffect(() => {
    for (const j of jobs) {
      if (j.kind !== "split" || j.slug !== slug || j.state !== "done" || splitsSeen.current.has(j.id)) continue;
      splitsSeen.current.add(j.id);
      const group = j.stems?.[0];
      if (group && (j.finished_at ?? 0) * 1000 > openedAt.current)
        setMixer((m) => ({ ...m, split: [...new Set([...(m.split ?? []), group])] }));
    }
  }, [jobs, slug]);

  // --- save mixer + practice settings (shortly after the last change) ----------------
  const loaded = useRef(false);
  useEffect(() => {
    if (!song) return;
    if (!loaded.current) {
      loaded.current = true;
      return;
    }
    const t = setTimeout(() => api.saveProject(slug, { mixer, ui: practice }).catch(() => {}), 400);
    return () => clearTimeout(t);
  }, [mixer, practice, slug, song]);

  function chooseRun(name: string) {
    if (name === runName) return;
    handoff.current = live.current ? { ...live.current } : null; // carry on from the same spot
    setPrevRun(runName);
    setRunName(name);
    void api.saveProject(slug, { run: name });
  }

  // A/B: the separation played before this one (or any other one).
  const otherRun =
    song && song.runs.length > 1
      ? (song.runs.find((r) => r.name === prevRun && r.name !== runName) ?? song.runs.find((r) => r.name !== runName) ?? null)
      : null;
  const flip = useRef<() => void>(() => {});
  flip.current = () => otherRun && chooseRun(otherRun.name);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key.toLowerCase() === "x") flip.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // A menu keeps the keyboard after a choice; give it back, so Space plays.
  useEffect(() => {
    const onChange = (e: Event) => e.target instanceof HTMLSelectElement && !e.target.closest(".modal") && e.target.blur();
    window.addEventListener("change", onChange);
    return () => window.removeEventListener("change", onChange);
  }, []);

  const job = activeJob(jobs, slug);
  const run = song?.runs.find((r) => r.name === runName) ?? null;
  const analysis = song?.analysis_full ?? null;

  return (
    <div className="song">
      <Header
        info={info}
        title={song?.title ?? ""}
        titleTip={song?.title}
        tabs={
          <nav className="tabs" aria-label="Views">
            {TABS.map(([id, label]) => (
              <button key={id} className={tab === id ? "here" : ""} aria-pressed={tab === id} disabled={!run} onClick={() => setTab(id)}>
                {label}
              </button>
            ))}
          </nav>
        }
        actions={
          !WEB && <button disabled={!song || !!job} onClick={() => setSeparateOpen(true)}>
            {song && !song.runs.length ? "Separate" : "Separate again"}
          </button>
        }
        more={
          !WEB && <button disabled={!run} onClick={() => setExportOpen(true)} title="Save the mix or the stems (E key)">
            Export
          </button>
        }
      />

      {run && song ? (
        <Mixdesk
          key={run.name}
          slug={slug}
          run={run}
          tab={tab}
          setTab={setTab}
          analysis={analysis}
          analysing={job?.kind === "analyse"}
          findingChords={job?.kind === "chords"}
          canAnalyse={!job}
          onAnalysisChanged={() => reload(true)}
          mixer={mixer}
          setMixer={setMixer}
          practice={practice}
          setPractice={setPractice}
          onExport={() => setExportOpen(true)}
          jobs={jobs}
          live={live}
          handoff={handoff}
          runs={song.runs}
          chooseRun={chooseRun}
          otherRun={otherRun}
        />
      ) : (
        <div className="centre">
          {error ? (
            <p className="error-text">{error}</p>
          ) : song && !job && !WEB ? (
            <>
              <p>This song hasn't been separated yet.</p>
              <button className="primary" onClick={() => setSeparateOpen(true)}>
                Separate
              </button>
            </>
          ) : null}
        </div>
      )}

      <Notices jobs={jobs} slug={slug} since={openedAt.current} />

      {separateOpen && song && (
        <SeparateDialog songs={[{ slug, title: song.title }]} info={info} jobs={jobs} onClose={() => setSeparateOpen(false)} />
      )}
      {exportOpen && run && song && (
        <ExportDialog
          slug={slug}
          run={run}
          mixer={mixer}
          duration={run.audio_seconds ?? song.duration ?? 0}
          loop={practice.loop}
          transpose={practice.transpose}
          speed={practice.speed}
          capo={practice.capo}
          metre={practice.metre}
          jobs={jobs}
          onClose={() => setExportOpen(false)}
        />
      )}
    </div>
  );
}

/** What the engine is doing with this song, and what went wrong: over the page, so nothing moves. */
function Notices({ jobs, slug, since }: { jobs: Job[]; slug: string; since: number }) {
  const [closed, setClosed] = useState<number[]>([]);
  const mine = jobs.filter((j) => j.slug === slug);
  const running = mine.filter((j) => j.state === "running" || j.state === "queued");
  // The last job of each kind, if it failed while this song was open.
  const failed = mine.filter(
    (j) =>
      j.state === "failed" &&
      (j.finished_at ?? 0) * 1000 > since &&
      !closed.includes(j.id) &&
      !mine.some((k) => k.kind === j.kind && k.id > j.id),
  );
  if (!running.length && !failed.length) return null;
  return (
    <div className="notices" role="status">
      {failed.map((j) => (
        <div key={j.id} className="notice bad">
          <div className="error-text">
            {FAILED[j.kind] ?? "That didn't work"}: {j.error}
          </div>
          <button className="small" onClick={() => setClosed((c) => [...c, j.id])}>
            Close
          </button>
        </div>
      ))}
      {running.map((j) => (
        <div key={j.id} className="notice">
          <JobProgress job={j} showTitle={false} />
        </div>
      ))}
    </div>
  );
}

const FAILED: Partial<Record<Job["kind"], string>> = {
  separate: "Separating the song didn't work",
  split: "Splitting the stem didn't work",
  analyse: "Finding the beats, key and chords didn't work",
  chords: "Finding the chords didn't work",
  notes: "Finding the notes didn't work",
  lyrics: "Finding the lyrics didn't work",
  pitch: "Preparing the high-quality key didn't work",
  web: "Making the web package didn't work",
};

/** One tab's page. Tabs already opened stay in place, hidden and asleep, so coming back is instant. */
const TabView = memo(
  function TabView({ open, label, children }: { open: boolean; label: string; children: ReactNode }) {
    const [used, setUsed] = useState(open);
    useEffect(() => {
      if (open) setUsed(true);
    }, [open]);
    if (!open && !used) return null;
    return (
      <main className={`view ${open ? "" : "hidden"}`} aria-label={label} aria-hidden={!open}>
        {children}
      </main>
    );
  },
  (before, after) => !before.open && !after.open,
);

function runInfo(r: Run): string {
  const parts = [r.model_name];
  if (r.device_name) parts.push(`on ${r.device_name}`);
  if (r.separate_seconds != null) parts.push(`took ${formatDuration(r.separate_seconds)}`);
  if (r.residual_db != null)
    parts.push(`stems add back up to the original within ${r.residual_db.toFixed(0)} dB (lower = closer)`);
  if (r.finished_at) parts.push(new Date(r.finished_at).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }));
  return parts.join(" · ");
}

function runLabel(r: Run): string {
  if (!r.excerpt) return `${r.model_name}`;
  const m = r.name.match(/__excerpt-([\d.]+)s-([\d.]+)s/);
  return `${r.model_name} — test excerpt${m ? ` (${m[2]} s from ${m[1]} s)` : ""}`;
}

// --- the player, mixer and practice tools for one run -------------------------------------
type MixdeskProps = {
  slug: string;
  run: Run;
  tab: Tab;
  setTab: (t: Tab) => void;
  analysis: Analysis | null;
  analysing: boolean;
  findingChords: boolean;
  canAnalyse: boolean;
  onAnalysisChanged: () => void;
  mixer: Mixer;
  setMixer: Dispatch<SetStateAction<Mixer>>;
  practice: PracticeSettings;
  setPractice: Dispatch<SetStateAction<PracticeSettings>>;
  onExport: () => void;
  jobs: Job[];
  live: MutableRefObject<Handoff | null>;
  handoff: MutableRefObject<Handoff | null>;
  runs: Run[];
  chooseRun: (name: string) => void;
  otherRun: Run | null; // for A/B
};

function Mixdesk({
  slug,
  run,
  tab,
  setTab,
  analysis,
  analysing,
  findingChords,
  canAnalyse,
  onAnalysisChanged,
  mixer,
  setMixer,
  practice,
  setPractice,
  onExport,
  jobs,
  live,
  handoff,
  runs,
  chooseRun,
  otherRun,
}: MixdeskProps) {
  // a track's piano-roll or score button: that tab, with that track
  const [focus, setFocus] = useState<{ stem: string; n: number } | null>(null);
  const [panelOpen, setPanelOpen] = useSaved("practice", true);
  const [lines, setLines] = useSaved<GridLines>("grid", "bars");
  const [showBars, setShowBars] = useSaved("barNumbers", true); // the numbers over the tracks and the piano roll
  const rowsHeight = (showBars ? 22 : 14) + 34 + 4; // px: bar numbers, chords, the gold line under them
  const [laneH, setLaneH] = useSaved<number | null>("laneHeight", null); // null: the tracks share the height
  const playerRef = useRef<Player | null>(null);
  const [loadedStems, setLoadedStems] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [peaks, setPeaks] = useState<Record<string, Float32Array>>({});
  const [duration, setDuration] = useState(run.audio_seconds ?? 0); // known before the audio is loaded
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(() => Math.max(0, (handoff.current?.songTime ?? 0) - (run.start || 0)));
  const [memory, setMemory] = useState(0);
  // Pitch options for key changes (app-wide, saved in settings.json).
  const [keepTone, setKeepTone] = useState(true);
  const [drumsKeepPitch, setDrumsKeepPitch] = useState(true);
  const [hq, setHq] = useState(false);
  const [hqState, setHqState] = useState<"" | "preparing" | "loading" | "ready" | "failed">("");
  useEffect(() => {
    api
      .settings()
      .then((s) => {
        setKeepTone(s.keep_tone ?? true);
        setDrumsKeepPitch(s.drums_keep_pitch ?? true);
        setHq(s.hq_pitch ?? false);
      })
      .catch(() => {});
  }, []);
  const [dragLoop, setDragLoop] = useState<Loop | null>(null);
  const [view, setView] = useState<View>(() => {
    // the part of the song on screen: all of it, or the same part when switching separation (A/B)
    const h = handoff.current?.view;
    const len = run.audio_seconds ?? 0;
    const at = run.start || 0;
    if (h && len && h.start >= at && h.end <= at + len + 0.01) return { start: h.start - at, end: h.end - at };
    return { start: 0, end: len };
  });
  const [follow, setFollow] = useState(true); // keep the playhead on screen while playing
  const lanesRef = useRef<HTMLDivElement>(null); // the tracks and the rows above them, as wide as what scrolls
  const timelineRef = useRef<HTMLDivElement>(null);
  const timelineBox = useSize(timelineRef);
  // What plays: the stems, with the parts of a stem that's split further in its place.
  const tracks = useMemo(() => playingTracks(run, mixer), [run, mixer.split]); // eslint-disable-line react-hooks/exhaustive-deps
  const rows = useMemo(() => shownRows(run, mixer), [run, mixer.split]); // eslint-disable-line react-hooks/exhaustive-deps
  const allLoaded = tracks.every((t) => loadedStems.includes(t));
  const [splitOpen, setSplitOpen] = useState<Group | null>(null);
  const [notesOpen, setNotesOpen] = useState(false);
  const [sumPeaks, setSumPeaks] = useState<Record<string, Float32Array>>({}); // a split group's own waveform
  const splitJob = jobs.find((j) => j.slug === slug && j.kind === "split" && (j.state === "queued" || j.state === "running"));

  // --- beat grid in this run's time (an excerpt starts later in the song) -------------
  // The time signature in use: chosen by hand, or the detected one.
  const metre = (analysis && practice.metre && analysis.metres?.[practice.metre]) || analysis;
  const grid = useMemo(() => {
    if (!analysis || !metre) return null;
    const shift = (t: number) => t - (run.start || 0);
    const beats = metre.beats.map(shift);
    const downbeats = metre.downbeats.map(shift).filter((t) => t >= -0.01);
    // Chord names follow the key change, spelled for the new key.
    const st = practice.transpose;
    const flats = usesFlats(transposeKey(analysis.key.name, st));
    const chords = (analysis.chords?.segments ?? []).map((s) => ({
      ...s,
      start: shift(s.start),
      end: shift(s.end),
      chord: transposeChord(s.chord, st, flats),
    }));
    return { beats, downbeats, numbers: metre.beat_numbers, chords };
  }, [analysis, metre, run.start, practice.transpose]);

  const lineGrid: Grid | null = useMemo(() => (grid ? { beats: grid.beats, bars: grid.downbeats } : null), [grid]);

  const snap = useCallback(
    (t: number, free = false) => {
      if (free || !grid || practice.snap === "off") return t;
      const points = practice.snap === "bar" ? grid.downbeats : grid.beats;
      let best = t;
      let bestDist = Infinity;
      for (const p of points) {
        const d = Math.abs(p - t);
        if (d < bestDist) {
          bestDist = d;
          best = p;
        }
      }
      return Math.max(0, Math.min(best, duration || best));
    },
    [grid, practice.snap, duration],
  );

  // --- load every stem of this run (in parallel); reload only if the run changed on disk ---
  // A part's version: splitting again writes new files with the same names.
  const versionOf = (track: string) => (groupOf(track) ? (run.splits[groupOf(track)!]?.finished_at ?? "") : "");
  const tracksKey = tracks.map((t) => `${t}@${versionOf(t)}`).join(",");
  const firstLoad = useRef(true);
  useEffect(() => {
    // Splitting or joining a stem changes what plays: carry on from the same spot afterwards.
    if (!firstLoad.current && !handoff.current && live.current) handoff.current = { ...live.current };
    firstLoad.current = false;
    setPlaying(false);
    const player = new Player(run.sample_rate);
    playerRef.current = player;
    const abort = new AbortController();
    setLoadedStems([]);
    setPeaks({});
    setLoadError("");
    const runKey = `${slug}|${run.name}|${run.finished_at}`;
    forgetOthers(runKey, tracks.map((t) => `${t}@${versionOf(t)}`));
    for (const stem of tracks) {
      const version = versionOf(stem);
      const v = version ? `?v=${encodeURIComponent(version)}` : "";
      const urls = [api.stemUrl(slug, run.name, stem, "flac") + v, api.stemUrl(slug, run.name, stem, "wav") + v];
      const kept = decoded.get(`${runKey}|${stem}@${version}`);
      const ready = kept
        ? Promise.resolve().then(() => player.addDecoded(stem, kept.buffer))
        : WEB
          ? webAudio(slug, stem).then((a) => player.load(stem, [a.url], abort.signal, a.samples / (run.sample_rate || 44100)))
          : player.load(stem, urls, abort.signal);
      ready
        .then(() => {
          if (abort.signal.aborted) return;
          const buf = player.buffer(stem)!;
          // 100 peaks per second, so zooming in still shows detail
          const pk = kept?.peaks ?? computePeaks(buf, Math.max(3000, Math.ceil(buf.duration * 100)));
          remember(runKey, `${stem}@${version}`, buf, pk);
          setPeaks((p) => ({ ...p, [stem]: pk }));
          setLoadedStems((s) => [...s, stem]);
          setDuration((d) => (Math.abs(d - player.duration) < 0.05 ? d : player.duration));
          setMemory(player.memoryBytes());
        })
        .catch((e) => !abort.signal.aborted && setLoadError(String(e.message ?? e)));
    }
    return () => {
      abort.abort();
      player.close();
      playerRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, run.name, run.finished_at, tracksKey]);

  useEffect(() => {
    if (allLoaded) playerRef.current?.setOrder(tracks);
  }, [allLoaded, tracks]);

  // A split group's own waveform: its parts played together (a moment after they're loaded).
  useEffect(() => {
    if (!allLoaded) return;
    const t = setTimeout(() => {
      for (const g of shownGroups(run, mixer)) {
        const key = `${slug}|${run.name}|${g}|${run.splits[g]!.finished_at}`;
        let pk = groupPeaks.get(key);
        if (!pk) {
          const buffers = run.splits[g]!.parts.map((p) => playerRef.current?.buffer(p)).filter((b): b is AudioBuffer => !!b);
          if (!buffers.length) continue;
          pk = computeSumPeaks(buffers, Math.max(3000, Math.ceil(buffers[0].duration * 100)));
          groupPeaks.set(key, pk);
        }
        const done = pk;
        setSumPeaks((s) => ({ ...s, [g]: done }));
      }
    }, 50);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allLoaded, tracksKey, slug, run.name]);

  // --- settings -> player -------------------------------------------------------------
  const settings = useCallback((stem: string): StemSettings => ({ ...defaultStemSettings(), ...mixer.stems[stem] }), [mixer]);
  const heardTracks = useMemo(() => audibleTracks(tracks, mixer), [tracks, mixer]);
  useEffect(() => {
    const player = playerRef.current;
    if (!player) return;
    for (const track of tracks) {
      const st = settings(track);
      const g = groupOf(track); // a part also goes through its group's fader and pan
      const gs = g ? settings(g) : null;
      const gain = dbToGain(st.volume_db) * (gs ? dbToGain(gs.volume_db) : 1) * Math.pow(10, undoDb(run, track) / 20);
      player.setChannel(track, heardTracks.has(track) ? gain : 0, st.pan, gs?.pan ?? 0);
    }
    player.setMaster(dbToGain(mixer.master_db));
  }, [mixer, run, loadedStems, settings, tracks, heardTracks]);

  useEffect(() => {
    playerRef.current?.setLoop(practice.loop_on ? practice.loop : null);
  }, [practice.loop, practice.loop_on, loadedStems]);

  useEffect(() => {
    const p = playerRef.current;
    // (the first speed or key change makes a second copy of the audio for the stretcher: show it)
    void p?.setSpeed(practice.speed).then(() => setMemory(p.memoryBytes()));
  }, [practice.speed, loadedStems]);

  useEffect(() => {
    const p = playerRef.current;
    void p?.setTranspose(practice.transpose).then(() => setMemory(p.memoryBytes()));
  }, [practice.transpose, loadedStems]);

  useEffect(() => {
    playerRef.current?.setPitchOptions({ keepTone, drumsKeepPitch });
  }, [keepTone, drumsKeepPitch, loadedStems]);
  const changePitchOption = useCallback((change: { keep_tone?: boolean; drums_keep_pitch?: boolean; hq_pitch?: boolean }) => {
    if (change.keep_tone !== undefined) setKeepTone(change.keep_tone);
    if (change.drums_keep_pitch !== undefined) setDrumsKeepPitch(change.drums_keep_pitch);
    if (change.hq_pitch !== undefined) setHq(change.hq_pitch);
    void api.saveSettings(change).catch(() => {});
  }, []);

  // High quality: ask the engine for a Rubber Band render of this key (it queues one if it
  // isn't there yet); when it's ready, decode it and let the player switch to it.
  const pitchJobsDone = jobs.filter((j) => j.slug === slug && j.kind === "pitch" && j.state === "done").length;
  const pitchJobFailed = jobs.some((j) => j.slug === slug && j.kind === "pitch" && j.state === "failed");
  useEffect(() => {
    const p = playerRef.current;
    if (!p || !allLoaded) return;
    const semis = practice.transpose;
    if (!hq || semis === 0) {
      void p.useBaked(null).then(() => setMemory(p.memoryBytes()));
      setHqState("");
      return;
    }
    let stale = false;
    const skip = drumsKeepPitch && tracks.includes("drums") && tracks.length > 1 ? ["drums"] : [];
    api
      .pitched(slug, run.name, semis, keepTone, skip, tracks)
      .then(async (r) => {
        if (stale) return;
        if (!r.ready) {
          setHqState("preparing"); // a job is rendering it; when it's done this runs again
          return;
        }
        setHqState("loading");
        const buffers = new Map<string, AudioBuffer>();
        await Promise.all(
          r.stems.map(async (stem) => {
            const v = groupOf(stem) ? `?v=${encodeURIComponent(run.splits[groupOf(stem)!]?.finished_at ?? "")}` : "";
            const res = await fetch(api.pitchedUrl(slug, run.name, r.tag, stem) + v);
            if (!res.ok) throw new Error(`${res.status}`);
            buffers.set(stem, await p.ctx.decodeAudioData(await res.arrayBuffer()));
          }),
        );
        if (stale) return;
        await p.useBaked(semis, buffers);
        setMemory(p.memoryBytes());
        setHqState("ready");
      })
      .catch(() => !stale && setHqState("failed"));
    return () => {
      stale = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hq, practice.transpose, keepTone, drumsKeepPitch, loadedStems, pitchJobsDone, slug, run.name]);

  // The piano roll's "Hear notes": played by the player, in the key shown.
  const hearNotes = useCallback(
    (notes: number[][] | null) => playerRef.current?.setNotes(notes, practice.transpose),
    [practice.transpose],
  );

  const setTranspose = useCallback(
    (n: number) => setPractice((p) => ({ ...p, transpose: Math.max(-6, Math.min(6, n)) })),
    [setPractice],
  );

  useEffect(() => {
    if (grid) playerRef.current?.setBeats(grid.beats, grid.numbers);
  }, [grid, loadedStems]);

  useEffect(() => {
    playerRef.current?.setClick(practice.click_on && !!grid, dbToGain(practice.click_db));
  }, [practice.click_on, practice.click_db, grid, loadedStems]);

  // --- playhead: follow the audio clock while playing ------------------------------------
  const latencySamples = useRef<number[]>([]);
  const [latency, setLatency] = useState(0);
  useEffect(() => {
    const t = setInterval(() => {
      const xs = latencySamples.current.splice(0);
      if (xs.length) setLatency(xs.sort((a, b) => a - b)[xs.length >> 1]);
    }, 2000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const p = playerRef.current;
      if (p) {
        // (while another separation or a split loads, stay where you were)
        if (!handoff.current) setPosition(p.heardPosition); // what you hear, not what's queued for the speakers
        if (p.isPlaying) latencySamples.current.push(p.outputLatencyMs());
        if (p.isPlaying && p.position >= p.duration - 0.005) {
          p.pause();
          setPlaying(false);
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  // Another window took over: stop playing here (two players at once would be confusing).
  useEffect(() => {
    const stop = () => {
      const p = playerRef.current;
      if (p?.isPlaying) {
        p.pause();
        setPlaying(false);
      }
    };
    window.addEventListener(INACTIVE_EVENT, stop);
    return () => window.removeEventListener(INACTIVE_EVENT, stop);
  }, []);

  const togglePlay = useCallback(() => {
    const p = playerRef.current;
    if (!p || !allLoaded) return;
    if (p.isPlaying) {
      p.pause();
      setPlaying(false);
    } else {
      void p.play().then(() => setPlaying(true));
    }
  }, [allLoaded]);

  const seek = useCallback((t: number) => {
    setFollow(true);
    playerRef.current?.seek(t);
    setPosition(playerRef.current?.position ?? t);
  }, []);

  // --- zoom ----------------------------------------------------------------------------------
  const viewFor = useRef(run.audio_seconds ?? 0);
  useEffect(() => {
    if (!duration || viewFor.current === duration) return;
    viewFor.current = duration;
    setView({ start: 0, end: duration });
  }, [duration]);
  const span = Math.max(1e-6, view.end - view.start);
  const zoomed = duration > 0 && span < duration - 0.01;

  /** New view of `newSpan` seconds, keeping time `anchor` at the same place on screen. */
  const zoomTo = useCallback(
    (newSpan: number, anchor?: number) => {
      if (!duration) return;
      setView((v) => {
        const cur = Math.max(1e-6, v.end - v.start);
        const s2 = Math.max(Math.min(MIN_VIEW_SECONDS, duration), Math.min(duration, newSpan));
        const pos = playerRef.current?.position ?? 0;
        const at = anchor ?? (pos >= v.start && pos <= v.end ? pos : v.start + cur / 2);
        const frac = (at - v.start) / cur;
        const start = Math.max(0, Math.min(duration - s2, at - frac * s2));
        return { start, end: start + s2 };
      });
    },
    [duration],
  );
  const zoomIn = useCallback(() => zoomTo(span / ZOOM_STEP), [zoomTo, span]);
  const zoomOut = useCallback(() => zoomTo(span * ZOOM_STEP), [zoomTo, span]);
  const zoomFit = useCallback(() => {
    if (duration) setView({ start: 0, end: duration });
  }, [duration]);
  const zoomWindow = useCallback(
    (from: number, to: number) => {
      if (!duration) return;
      const w = Math.min(duration, Math.max(MIN_VIEW_SECONDS, to - from));
      const start = Math.max(0, Math.min(duration - w, (from + to - w) / 2));
      setView({ start, end: start + w });
      const pos = playerRef.current?.position ?? 0;
      if (pos < start || pos > start + w) setFollow(false); // stay on what was picked, not on the playhead
    },
    [duration],
  );
  // The slider: 0 = the whole song, 1 = the closest, each step the same amount of zoom.
  const mostZoom = Math.max(1.001, duration / MIN_VIEW_SECONDS);
  const across: Zoom = {
    value: duration ? Math.max(0, Math.min(1, Math.log(duration / span) / Math.log(mostZoom))) : 0,
    set: (x) => zoomTo(duration / Math.pow(mostZoom, x)),
    less: zoomOut,
    more: zoomIn,
  };
  const panTo = useCallback(
    (start: number) => setView((v) => {
      const w = v.end - v.start;
      const s0 = Math.max(0, Math.min(duration - w, start));
      return { start: s0, end: s0 + w };
    }),
    [duration],
  );

  // Trackpad / mouse wheel over the lanes (and the piano roll): pinch or Cmd/Ctrl+scroll zooms
  // around the mouse, sideways scroll (or Shift+scroll) moves along the song. Plain scrolling scrolls the page.
  // x / w: the mouse position and the width of the time area, in px.
  const onTimeWheel = useCallback(
    (e: WheelEvent, x: number, w: number) => {
      if (x < 0 || !duration) return;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        setView((v) => {
          const cur = v.end - v.start;
          const at = v.start + (x / w) * cur;
          const s2 = Math.max(Math.min(MIN_VIEW_SECONDS, duration), Math.min(duration, cur * Math.exp(e.deltaY * 0.01)));
          const start = Math.max(0, Math.min(duration - s2, at - (x / w) * s2));
          return { start, end: start + s2 };
        });
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
        setView((v) => {
          const cur = v.end - v.start;
          const start = Math.max(0, Math.min(duration - cur, v.start + (d / w) * cur));
          return { start, end: start + cur };
        });
        setFollow(false);
      }
    },
    [duration],
  );
  useEffect(() => {
    const el = lanesRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      const r = el.getBoundingClientRect();
      if (e.altKey) {
        e.preventDefault();
        tallBy.current(Math.exp(-(Math.abs(e.deltaY) > Math.abs(e.deltaX) ? e.deltaY : e.deltaX) * 0.004));
      } else onTimeWheel(e, e.clientX - r.left - HEAD_WIDTH, r.width - HEAD_WIDTH);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [onTimeWheel]);

  // Track height: shared out over the screen (null), or as tall as you like (then they scroll).
  const sharedH = Math.max(LANE_MIN, (timelineBox.h - rowsHeight) / Math.max(1, rows.length));
  const setTall = (h: number) => setLaneH(h <= sharedH + 0.5 ? null : Math.min(LANE_MAX, h));
  const tallBy = useRef((_: number) => {});
  tallBy.current = (f) => setTall((laneH ?? sharedH) * f);
  const tall: Zoom = {
    value: laneH === null ? 0 : Math.max(0, Math.min(1, (laneH - sharedH) / Math.max(1, LANE_MAX - sharedH))),
    set: (x) => setTall(sharedH + x * (LANE_MAX - sharedH)),
    less: () => tallBy.current(1 / 1.35),
    more: () => tallBy.current(1.35),
  };

  // While playing, turn the page when the playhead reaches the edge of the view.
  useEffect(() => {
    if (!playing || !follow || !zoomed) return;
    if (position > view.end - span * 0.02 || position < view.start) panTo(position - span * 0.05);
  }, [position, playing, follow, zoomed, view.start, view.end, span, panTo]);

  const setSpeed = useCallback(
    (speed: number) => setPractice((p) => ({ ...p, speed: Math.round(Math.max(MIN_SPEED, Math.min(MAX_SPEED, speed)) * 100) / 100 })),
    [setPractice],
  );

  const setLoopPoint = useCallback(
    (which: "start" | "end") => {
      const t = snap(playerRef.current?.position ?? 0);
      setPractice((p) => {
        const cur = p.loop ?? { start: 0, end: duration };
        let loop = which === "start" ? { start: t, end: Math.max(cur.end, t) } : { start: Math.min(cur.start, t), end: t };
        if (loop.end - loop.start < 0.05) loop = which === "start" ? { start: t, end: duration } : { start: 0, end: t };
        return { ...p, loop, loop_on: true };
      });
    },
    [snap, duration, setPractice],
  );

  // --- keyboard ----------------------------------------------------------------------------
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest(".modal") || ["TEXTAREA", "SELECT"].includes(t.tagName)) return;
      if (t.tagName === "INPUT" && !["range", "checkbox"].includes((t as HTMLInputElement).type)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const p = playerRef.current;
      const key = e.key.toLowerCase();
      if (e.code === "Space") {
        e.preventDefault();
        togglePlay();
      } else if (e.code === "Home" || e.code === "Enter") {
        e.preventDefault();
        seek(practice.loop_on && practice.loop ? practice.loop.start : 0);
      } else if ((e.code === "ArrowLeft" || e.code === "ArrowRight") && t.tagName !== "INPUT" && p) {
        e.preventDefault();
        seek(p.position + (e.code === "ArrowLeft" ? -5 : 5));
      } else if (key === "e" && !WEB) onExport();
      else if (key === "l") setPractice((s) => ({ ...s, loop_on: !s.loop_on && !!s.loop }));
      else if (key === "a") setLoopPoint("start");
      else if (key === "b") setLoopPoint("end");
      else if (key === "c") setPractice((s) => ({ ...s, click_on: !s.click_on }));
      else if (e.key === "+" || e.key === "=") zoomIn();
      else if (e.key === "-" || e.key === "_") zoomOut();
      else if (e.key === "0") zoomFit();
      else if (["1", "2", "3", "4"].includes(e.key)) setTab(TABS[Number(e.key) - 1][0]);
      else if (e.key === ",") setTranspose(practice.transpose - 1);
      else if (e.key === ".") setTranspose(practice.transpose + 1);
      else if (e.key === "[") setSpeed(practice.speed - 0.05);
      else if (e.key === "]") setSpeed(practice.speed + 0.05);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [togglePlay, seek, onExport, setTab, setPractice, setLoopPoint, setSpeed, setTranspose, zoomIn, zoomOut, zoomFit, practice.speed, practice.transpose, practice.loop, practice.loop_on]);

  // --- A/B: report where we are; after a switch, carry on from the same spot ---------------
  useEffect(() => {
    const s = run.start || 0;
    live.current = { songTime: position + s, playing, view: view.end > view.start ? { start: view.start + s, end: view.end + s } : null };
  }, [position, playing, view, run.start, live]);
  useEffect(() => {
    if (!allLoaded || !duration) return;
    const h = handoff.current;
    handoff.current = null;
    const p = playerRef.current;
    if (!h || !p) return;
    const s = run.start || 0;
    const t = Math.max(0, Math.min(duration, h.songTime - s));
    p.seek(t);
    setPosition(t);
    if (h.view) {
      const start = Math.max(0, h.view.start - s);
      const end = Math.min(duration, h.view.end - s);
      if (end - start > 1) setView({ start, end });
    }
    if (h.playing) void p.play().then(() => setPlaying(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allLoaded, duration]);

  const update = (stem: string, change: Partial<StemSettings>) =>
    setMixer((m) => ({ ...m, stems: { ...m.stems, [stem]: { ...defaultStemSettings(), ...m.stems[stem], ...change } } }));

  // --- display helpers ---------------------------------------------------------------------
  const ready = allLoaded;
  const shownLoop = dragLoop ?? practice.loop;
  const loopOn = practice.loop_on || !!dragLoop;
  const playheadVisible = duration > 0 && position >= view.start && position <= view.end;
  const barBeat = grid ? whereInBar(grid.beats, grid.numbers, grid.downbeats, position) : null;
  const chordIdx = grid ? grid.chords.findIndex((c) => position >= c.start && position < c.end) : -1;
  const nowChord = chordIdx >= 0 ? grid!.chords[chordIdx] : null;
  const nextChord = grid ? grid.chords.slice(chordIdx + 1).find((c) => c.chord !== "N" && c.chord !== nowChord?.chord) : null;
  const keyName = analysis ? transposeKey(analysis.key.name, practice.transpose) : null;
  const tempo = metre?.tempo ?? null;

  /** The bar a time is in (1 = the first downbeat). */
  const barAt = (t: number) => (grid ? Math.max(1, grid.downbeats.filter((d) => d <= t + 0.05).length) : 0);
  const showing = !duration
    ? ""
    : !grid
      ? zoomed
        ? `Showing ${formatTime(view.start)} to ${formatTime(view.end)}`
        : "Showing the whole song"
      : zoomed
        ? `Showing bars ${barAt(view.start)} to ${barAt(view.end - 0.1)}`
        : `Showing all ${grid.downbeats.length} bars`;
  const onBarLine = (t: number) => !!grid && (t >= duration - 0.1 || grid.downbeats.some((d) => Math.abs(d - t) < 0.03));
  const loopBars =
    grid && practice.loop && onBarLine(practice.loop.start) && onBarLine(practice.loop.end)
      ? barAt(practice.loop.start) === barAt(practice.loop.end - 0.1)
        ? `bar ${barAt(practice.loop.start)}`
        : `bars ${barAt(practice.loop.start)} to ${barAt(practice.loop.end - 0.1)}`
      : null;

  // The whole song's waveform, for the transport: every track added up, once they're all in.
  const overview = useMemo(() => {
    if (!allLoaded) return null;
    const all = tracks.map((t) => peaks[t]).filter(Boolean);
    if (!all.length) return null;
    const n = 1200;
    const out = new Float32Array(n);
    for (const pk of all) {
      const buckets = pk.length / 2;
      for (let i = 0; i < n; i++) {
        let top = 0;
        for (let k = Math.floor((i / n) * buckets); k < Math.floor(((i + 1) / n) * buckets); k++) top = Math.max(top, pk[k * 2 + 1], -pk[k * 2]);
        out[i] += top;
      }
    }
    const most = out.reduce((a, b) => Math.max(a, b), 0.001);
    return out.map((x) => x / most);
  }, [allLoaded, peaks, tracks]);

  function openWith(where: Tab, stem: string) {
    setFocus((f) => ({ stem, n: (f?.n ?? 0) + 1 }));
    setTab(where);
  }

  // The bar numbers and the chords, on top of the tracks and of the piano roll.
  const timeRows = (selected?: { start: number; end: number } | null, onChord?: (t: number) => void) => (
    <div className="time-rows">
      <div className={`time-row numbers ${showBars ? "" : "slim"}`}>
        <div className="side">
          <button
            className="bars-btn"
            aria-pressed={showBars}
            title={showBars ? "Hide the numbers (you can still drag here to set a loop)" : "Show the numbers"}
            onClick={() => setShowBars(!showBars)}
          >
            {grid ? "Bars" : "Time"}
          </button>
        </div>
        <Ruler
          duration={duration}
          view={view}
          downbeats={grid ? grid.downbeats : null}
          loop={shownLoop}
          loopOn={loopOn}
          snap={snap}
          onSeek={seek}
          onLoopDrag={setDragLoop}
          onLoopSet={(loop) => setPractice((s) => ({ ...s, loop, loop_on: true }))}
        />
      </div>
      <div className="time-row chords">
        <div className="side">
          <strong>Chords</strong>
          {!WEB && analysis && !onChord && (
            <ChordsFrom analysis={analysis} slug={slug} busy={findingChords} canRun={canAnalyse && !analysing} onChanged={onAnalysisChanged} />
          )}
        </div>
        {grid ? (
          <ChordStrip
            segments={grid.chords}
            view={view}
            position={position}
            selected={selected}
            onSeek={(t) => {
              onChord?.(t);
              seek(t);
            }}
          />
        ) : (
          <div className="wave">
            <div className="chords-note">
              {analysing ? (
                "Finding the beats, key and chords…"
              ) : (
                <>
                  {WEB ? "This song came without beats, key and chords." : "Beats, key and chords aren't found yet."}
                  {!WEB && <button className="small" disabled={!canAnalyse} onClick={() => api.analyse([slug])}>
                    Find them
                  </button>}
                </>
              )}
            </div>
          </div>
        )}
      </div>
      <div className="time-line" />
    </div>
  );
  const needsAnalysis = (what: string) => (
    <div className="centre">
      <p>{analysing ? "Finding the beats, key and chords…" : `${what} need the song's beats, key and chords first.`}</p>
      {!analysing && !WEB && (
        <button className="primary" disabled={!canAnalyse} onClick={() => api.analyse([slug])}>
          Find them
        </button>
      )}
    </div>
  );

  const metreLabel = practice.metre && analysis?.metres?.[practice.metre] ? practice.metre : (analysis?.metre ?? null);
  const metres = analysis?.metres ? Object.keys(analysis.metres) : [];
  const metreNote = metreLabel ? analysis?.metres?.[metreLabel]?.note : undefined;
  const hqNote =
    !hq || practice.transpose === 0 || !hqState
      ? ""
      : hqState === "ready"
        ? "HQ ready"
        : hqState === "failed" || (hqState === "preparing" && pitchJobFailed)
          ? "HQ didn't work"
          : "HQ on its way";

  return (
    <>
      <div className="work">
        <div className="views">
          <TabView open={tab === "stems"} label="Stems">
            <TimeBar
              lines={lines}
              setLines={setLines}
              hasBeats={!!grid}
              showing={showing}
              across={across}
              tall={tall}
              onFit={() => {
                zoomFit();
                setLaneH(null);
              }}
            >
              {runs.length > 1 && (
                <label title="Which separation plays">
                  <select value={run.name} onChange={(e) => chooseRun(e.target.value)}>
                    {runs.map((r) => (
                      <option key={r.name} value={r.name}>
                        {runLabel(r)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {otherRun && (
                <button
                  onClick={() => chooseRun(otherRun.name)}
                  title={`Switch to ${runLabel(otherRun)} at the same spot (X key). Levels, mutes and solos carry over.`}
                >
                  A/B
                </button>
              )}
              <button
                className="ghost"
                onClick={() => setMixer((m) => ({ master_db: 0, stems: {}, split: m.split }))}
                title="Every level to 0 dB, pan to the centre, no mute or solo"
              >
                Reset mixer
              </button>
              <button className={`ghost ${playing && zoomed && !follow ? "" : "quiet"}`} onClick={() => setFollow(true)} title="Keep the playhead on screen">
                Follow
              </button>
            </TimeBar>
            <div className="timeline" ref={timelineRef} style={{ "--controls": `${HEAD_WIDTH}px`, "--pos": duration ? (position - view.start) / span : 0 } as CSSProperties}>
              <div className="timeline-inner" ref={lanesRef}>
                {timeRows()}
                <div className="lanes">
                  {rows.map(({ track: stem, type }) => {
                    const st = settings(stem);
                    const group = (Object.keys(GROUPS) as Group[]).find((g) => (type === "group" ? g === stem : GROUPS[g].of.includes(stem)));
                    const canSplit = type === "stem" && group && GROUPS[group].of.every((s) => run.stems.includes(s));
                    const folded = stem === "keys-rest" ? (run.splits.keys?.folded ?? []) : [];
                    const on = type === "group" ? tracks.some((t) => groupOf(t) === stem && heardTracks.has(t)) : heardTracks.has(stem);
                    const name = fullName(stem);
                    return (
                      <div
                        key={`${type}-${stem}`}
                        className={`lane ${type} ${on ? "" : "off"}`}
                        style={{ "--c": stemColour(stem), ...(laneH !== null ? { flex: "none", height: laneH } : {}) } as CSSProperties}
                      >
                        <div className="lane-head">
                          <div className="lane-top">
                            <span
                              className="lane-name"
                              title={folded.length ? `Almost nothing was found for ${folded.map(fullName).join(" and ")}, so it's in here.` : undefined}
                            >
                              {shortName(stem)}
                              {folded.length > 0 && <small> + {folded.map(shortName).join(", ").toLowerCase()}</small>}
                            </span>
                            {WEB ? null : type !== "part" && group && splitJob?.stems?.[0] === group ? (
                              (type === "group" || stem === GROUPS[group].of[0]) && (
                                <span className="muted small-text" title={splitJob.message}>
                                  {splitJob.state === "queued" ? "Waiting…" : `Splitting ${Math.round(splitJob.progress * 100)}%`}
                                </span>
                              )
                            ) : type === "group" && group ? (
                              <>
                                <button
                                  className="split-btn"
                                  title={`Back to ${GROUPS[group].of.join(" and ")} (the parts are kept, so splitting again is instant)`}
                                  onClick={() => setMixer((m) => ({ ...m, split: (m.split ?? []).filter((x) => x !== group) }))}
                                >
                                  Join
                                </button>
                                {group === "keys" && (
                                  <button className="split-btn" title="Look for other instruments" onClick={() => setSplitOpen(group)}>
                                    Change
                                  </button>
                                )}
                              </>
                            ) : canSplit ? (
                              <button
                                className="split-btn"
                                title={
                                  group === "guitar"
                                    ? "Split into electric and acoustic guitar"
                                    : "Split piano and other together: piano, organ, synth, electric piano, rest"
                                }
                                onClick={() =>
                                  run.splits[group] ? setMixer((m) => ({ ...m, split: [...new Set([...(m.split ?? []), group])] })) : setSplitOpen(group)
                                }
                              >
                                Split
                              </button>
                            ) : null}
                            <span className="spacer" />
                            {stem !== "drums" && type !== "group" && (
                              <button className="sq" title={`The ${name} notes in the piano roll`} aria-label={`Open ${name} in the piano roll`} onClick={() => openWith("roll", stem)}>
                                <RollIcon />
                              </button>
                            )}
                            {type !== "group" && hasScore(stem) && (
                              <button className="sq" title={`The ${name} score`} aria-label={`Open the ${name} score`} onClick={() => openWith("scores", stem)}>
                                <ScoreIcon />
                              </button>
                            )}
                            <button
                              className={`sq mute ${st.mute ? "on" : ""}`}
                              title="Mute"
                              aria-label={`Mute ${name}`}
                              aria-pressed={st.mute}
                              onClick={(e) => {
                                update(stem, { mute: !st.mute });
                                e.currentTarget.blur();
                              }}
                            >
                              M
                            </button>
                            <button
                              className={`sq solo ${st.solo ? "on" : ""}`}
                              title="Solo (Option / Alt + click: solo only this one)"
                              aria-label={`Solo ${name}`}
                              aria-pressed={st.solo}
                              onClick={(e) => {
                                if (e.altKey) {
                                  setMixer((m) => {
                                    const stems = { ...m.stems };
                                    for (const s of new Set([...rows.map((r) => r.track), ...run.stems])) stems[s] = { ...defaultStemSettings(), ...stems[s], solo: s === stem };
                                    return { ...m, stems };
                                  });
                                } else update(stem, { solo: !st.solo });
                                e.currentTarget.blur();
                              }}
                            >
                              S
                            </button>
                          </div>
                          <div className="lane-level">
                            <input
                              type="range"
                              min={-60}
                              max={6}
                              step={0.5}
                              value={st.volume_db}
                              aria-label={`${name} level`}
                              title="Level (double-click: 0 dB)"
                              onChange={(e) => update(stem, { volume_db: Number(e.target.value) })}
                              onDoubleClick={() => update(stem, { volume_db: 0 })}
                            />
                            <span className="db">{dbLabel(st.volume_db)} dB</span>
                            <span className="pan">
                              <input
                                className="pan-slider"
                                type="range"
                                min={-1}
                                max={1}
                                step={0.02}
                                value={st.pan}
                                aria-label={`${name} pan`}
                                title="Pan (double-click: centre)"
                                onChange={(e) => update(stem, { pan: Number(e.target.value) })}
                                onDoubleClick={() => update(stem, { pan: 0 })}
                              />
                            </span>
                            <span className="pan-word">{panLabel(st.pan)}</span>
                          </div>
                        </div>
                        <Waveform
                          peaks={type === "group" ? sumPeaks[stem] : peaks[stem]}
                          duration={duration}
                          view={view}
                          colour={stemColour(stem)}
                          dim={!on}
                          faint={type === "group"}
                          grid={lineGrid}
                          lines={lines}
                          onSeek={seek}
                        />
                      </div>
                    );
                  })}
                </div>
                {playheadVisible && <div className="playhead" />}
              </div>
            </div>
          </TabView>

          <TabView open={tab === "roll"} label="Piano roll">
            <PianoRoll
              open={tab === "roll"}
              slug={slug}
              jobs={jobs}
              stems={rows.filter((r) => r.type !== "group").map((r) => r.track)}
              view={view}
              position={position}
              grid={grid}
              lineGrid={lineGrid}
              lines={lines}
              setLines={setLines}
              chords={grid?.chords}
              keyName={keyName}
              transpose={practice.transpose}
              showing={showing}
              across={across}
              zoomFit={zoomFit}
              zoomWindow={zoomWindow}
              rowsHeight={rowsHeight}
              timeRows={timeRows}
              onSeek={seek}
              onTimeWheel={onTimeWheel}
              onHearNotes={hearNotes}
              focus={focus}
              onFindNotes={() => setNotesOpen(true)}
            />
          </TabView>

          <TabView open={tab === "scores"} label="Scores">
            {analysis ? (
              <ScorePanel
                open={tab === "scores"}
                slug={slug}
                jobs={jobs}
                stems={rows.filter((r) => r.type !== "group").map((r) => r.track)}
                position={position}
                offset={run.start || 0}
                transpose={practice.transpose}
                metre={practice.metre}
                onSeek={seek}
                focus={focus}
                onFindNotes={() => setNotesOpen(true)}
              />
            ) : (
              needsAnalysis("Scores")
            )}
          </TabView>

          <TabView open={tab === "chords"} label="Chords">
            {analysis ? (
              <CifraPanel
                slug={slug}
                jobs={jobs}
                chords={analysis.chords}
                position={position}
                offset={run.start || 0}
                transpose={practice.transpose}
                capo={practice.capo}
                setCapo={(n) => setPractice((p) => ({ ...p, capo: n }))}
                onSeek={seek}
              />
            ) : (
              needsAnalysis("Chord charts")
            )}
          </TabView>
        </div>

        {panelOpen && (
          <Practice
            practice={practice}
            setPractice={setPractice}
            setSpeed={setSpeed}
            setTranspose={setTranspose}
            setLoopPoint={setLoopPoint}
            ready={ready}
            hasBeats={!!grid}
            keyName={analysis?.key.name ?? null}
            keepTone={keepTone}
            drumsKeepPitch={drumsKeepPitch}
            hq={hq}
            hqNote={hqNote}
            hasDrums={run.stems.includes("drums")}
            onPitchOption={changePitchOption}
            loopBars={loopBars}
          >
            <section className="about" aria-label="About this song">
              {analysis && !tempo?.steady && tempo && (
                <p>
                  The tempo moves between {Math.round(tempo.min_bpm)} and {Math.round(tempo.max_bpm)}.
                </p>
              )}
              {analysis && analysis.key.confidence < 0.5 && (
                <p>
                  The key could also be {analysis.key.alternative}.
                </p>
              )}
              {metreNote && <p>{metreNote.split(";")[0]}</p>}
              <details>
                <summary>{WEB ? "About the audio" : "About this separation"}</summary>
                <p>{WEB ? "MP3, 128 kbps" : runInfo(run)}</p>
                {memory > 0 && <p>Audio in memory: {Math.round(memory / 1e6)} MB</p>}
                {latency > 0 && <p title="The display is delayed by this much so it matches what you hear">Output delay: {latency} ms</p>}
              </details>
              <details>
                <summary>Keyboard</summary>
                <dl>
                  {KEYS.filter(([k]) => !WEB || !["X", "E"].includes(k)).map(([k, what]) => (
                    <FragmentRow key={k} k={k} what={what} />
                  ))}
                </dl>
              </details>
              {analysis && !WEB && (
                <button className="small" disabled={!canAnalyse || analysing} onClick={() => api.analyse([slug])} title="Run the beat, key and chord finding again">
                  {analysing ? "Finding beats, key, chords…" : "Find beats, key, chords again"}
                </button>
              )}
            </section>
          </Practice>
        )}
      </div>

      {loadError && (
        <div className="notices">
          <div className="notice bad">{loadError}</div>
        </div>
      )}

      <Transport
        ready={ready}
        playing={playing}
        onStart={() => seek(practice.loop_on && practice.loop ? practice.loop.start : 0)}
        onPlay={togglePlay}
        barBeat={barBeat ? `${barBeat.bar}.${barBeat.beat}` : grid ? "1.1" : null}
        position={position}
        duration={duration}
        chord={nowChord && nowChord.chord !== "N" ? nowChord.chord : undefined}
        nextChord={nextChord?.chord}
        overview={
          <Overview
            peaks={overview}
            duration={duration}
            view={view}
            position={position}
            loop={practice.loop_on ? practice.loop : null}
            loading={allLoaded ? null : { done: loadedStems.length, of: tracks.length }}
            onSeek={seek}
            onPan={(start) => {
              setFollow(false);
              panTo(start);
            }}
          />
        }
        facts={
          <>
            {analysis && (
              <span className={practice.transpose ? "changed" : ""}>
                Key <strong>{shortKey(keyName!)}</strong>
                {practice.transpose !== 0 && <strong> ({shortKey(analysis.key.name)})</strong>}
              </span>
            )}
            {tempo && (
              <span className={practice.speed !== 1 ? "changed" : ""}>
                Tempo <strong>{Math.round(tempo.bpm * practice.speed)}</strong>
                {practice.speed !== 1 && <strong> ({Math.round(tempo.bpm)})</strong>}
              </span>
            )}
            {metres.length > 1 ? (
              <select
                value={metreLabel ?? ""}
                aria-label="Time signature"
                title={`Time signature${analysis?.metre ? ` (found: ${analysis.metre})` : ""}. Change it if it's wrong: the bars, click and loop snap follow.`}
                onChange={(e) => setPractice((p) => ({ ...p, metre: e.target.value === analysis?.metre ? null : e.target.value }))}
              >
                {metres.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            ) : tempo ? (
              <strong>{tempo.time_signature}</strong>
            ) : null}
          </>
        }
        masterDb={mixer.master_db}
        setMasterDb={(db) => setMixer((m) => ({ ...m, master_db: db }))}
        masterLabel={dbLabel(mixer.master_db)}
        panelOpen={panelOpen}
        togglePanel={() => setPanelOpen(!panelOpen)}
      />

      {notesOpen && (
        <FindNotesDialog
          slug={slug}
          tracks={rows.filter((r) => r.type !== "group" && r.track !== "drums").map((r) => r.track)}
          onClose={() => setNotesOpen(false)}
        />
      )}
      {splitOpen && <SplitDialog slug={slug} run={run} group={splitOpen} onClose={() => setSplitOpen(null)} />}
    </>
  );
}

const KEYS: [string, string][] = [
  ["Space", "play, pause"],
  ["Home", "to the start, or the loop's"],
  ["← →", "5 seconds back, on"],
  ["A B L", "loop start, end, on or off"],
  ["[ ]", "slower, faster"],
  [", .", "key down, up"],
  ["C", "click"],
  ["+ − 0", "zoom in, out, fit"],
  ["1 2 3 4", "the four tabs"],
  ["X", "other separation (A/B)"],
  ["E", "export"],
];

function FragmentRow({ k, what }: { k: string; what: string }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{what}</dd>
    </>
  );
}

/** "Eb major" -> "Eb", "E minor" -> "Em". */
function shortKey(key: string): string {
  const [tonic, mode] = key.split(" ");
  return mode === "minor" ? `${tonic}m` : tonic;
}

/** Which chord finder's chords to use; for songs analysed before the trained finders, a button to run them. */
function ChordsFrom({
  analysis,
  slug,
  busy,
  canRun,
  onChanged,
}: {
  analysis: Analysis;
  slug: string;
  busy: boolean;
  canRun: boolean;
  onChanged: () => void;
}) {
  const [error, setError] = useState("");
  const sets = analysis.chord_sets ?? {};
  const available = CHORD_ENGINES.filter(([id]) => sets[id]);
  // Finders this song hasn't had yet (analysed before they existed, or one failed): offer to run them.
  const missing = CHORD_ENGINES.filter(([id]) => id !== "v1" && !sets[id]);
  if (busy) return <span className="muted small-text">Finding…</span>;
  const current = analysis.chord_engine ?? "v1";
  return (
    <div
      className="chords-from"
      title={analysis.chords?.method ? `Chords: ${analysis.chords.method}` : undefined}
    >
      {available.length > 1 && (
        <select
          value={current}
          onChange={(e) => {
            setError("");
            api
              .chooseChords(slug, e.target.value)
              .then(onChanged)
              .catch((err) => setError(String(err.message ?? err)));
          }}
          title="Which chord finder to use. Original: chord shapes on the separated stems. Original + notes: the same, helped by the piano and bass notes. Jiang: trained model, most chord types (sus, 7ths, 9ths, slash chords). BTC: trained model, no slash chords. The chord strip and the cifra follow (a cifra edited by hand keeps its chords until you press Reset chords)."
        >
          {available.map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
      )}
      {missing.length > 0 && (
        <button
          className="small"
          disabled={!canRun}
          onClick={() => api.findChords(slug).catch((err) => setError(String(err.message ?? err)))}
          title={`Find the chords with ${missing.map(([, l]) => l).join(", ")}. Original + notes listens to the piano and bass first; the trained models download the first time (about 40 MB). Beats, key and stems stay as they are.`}
        >
          + finders
        </button>
      )}
      {error && (
        <strong className="error-text" title={error}>
          !
        </strong>
      )}
    </div>
  );
}

/** Bar and beat number at a position (bar 1 = the first downbeat). */
function whereInBar(beats: number[], numbers: number[], downbeats: number[], t: number) {
  let i = -1;
  for (let k = 0; k < beats.length && beats[k] <= t + 0.001; k++) i = k;
  if (i < 0) return null;
  let bar = 0;
  for (const d of downbeats) if (d <= t + 0.001) bar++;
  return { bar: Math.max(bar, 0), beat: numbers[i] ?? 0 };
}

function dbLabel(db: number): string {
  if (db <= -60) return "−∞";
  return `${db > 0 ? "+" : db < 0 ? "−" : ""}${Math.abs(db).toFixed(1)}`;
}

function panLabel(pan: number): string {
  const v = Math.round(Math.abs(pan) * 100);
  if (v === 0) return "C";
  return `${pan < 0 ? "L" : "R"}${v}`;
}
