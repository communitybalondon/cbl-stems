import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Dispatch,
  type MutableRefObject,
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
import ScorePanel from "./ScorePanel";
import { usePanel } from "./panels";
import ExportDialog from "./ExportDialog";
import PianoRoll from "./PianoRoll";
import { Player, computePeaks, computeSumPeaks, dbToGain, type Loop } from "./player";
import { ChordStrip, Ruler } from "./Ruler";
import SeparateDialog, { JobProgress } from "./SeparateDialog";
import SplitDialog from "./SplitDialog";
import { GROUPS, audibleTracks, fullName, groupOf, mixerRows, playingTracks, shortName, shownGroups, undoDb, type Group } from "./tracks";
import { activeJob, INACTIVE_EVENT } from "./useJobs";
import { quitApp } from "./lifecycle";
import Waveform, { type Grid, type View } from "./Waveform";
import { semitoneLabel, transposeChord, transposeKey, usesFlats } from "./music";

const CONTROLS_WIDTH = 300; // px: the mixer strip on the left of each lane
const MIN_VIEW_SECONDS = 3; // the most you can zoom in
const ZOOM_STEP = 2;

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

  const job = activeJob(jobs, slug);
  const run = song?.runs.find((r) => r.name === runName) ?? null;
  const analysis = song?.analysis_full ?? null;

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

  if (error)
    return (
      <div className="page">
        <BackLink />
        <div className="banner error">{error}</div>
      </div>
    );
  if (!song) return <div className="page muted">Loading…</div>;

  return (
    <div className="page song">
      <header className="topbar">
        <BackLink />
        <h1 className="song-title">{song.title}</h1>
        <div className="spacer" />
        {song.runs.length > 0 && (
          <select value={runName ?? ""} onChange={(e) => chooseRun(e.target.value)} title="Which separation to play">
            {song.runs.map((r) => (
              <option key={r.name} value={r.name}>
                {runLabel(r)}
              </option>
            ))}
          </select>
        )}
        {otherRun && (
          <button
            className="ab"
            onClick={() => chooseRun(otherRun.name)}
            title={`A/B: switch to ${runLabel(otherRun)} at the same spot (key X). Faders, mutes and solos carry over.`}
          >
            A/B
          </button>
        )}
        <button disabled={!!job} onClick={() => setSeparateOpen(true)}>
          {song.runs.length ? "Separate again…" : "Separate…"}
        </button>
        {run && (
          <button className="primary" onClick={() => setExportOpen(true)}>
            Export…
          </button>
        )}
        {info?.packaged && (
          <button onClick={() => quitApp()} title="Stop CBL Stems (closing its window does too)">
            Quit
          </button>
        )}
      </header>

      {run && <div className="run-info muted small-text">{runInfo(run)}</div>}
      {job && <JobProgress job={job} showTitle={false} />}

      {run ? (
        <Mixdesk
          key={run.name}
          slug={slug}
          run={run}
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
        />
      ) : (
        !job && (
          <div className="empty">
            <p>This song hasn't been separated yet.</p>
            <button className="primary" onClick={() => setSeparateOpen(true)}>
              Separate…
            </button>
          </div>
        )
      )}

      {separateOpen && (
        <SeparateDialog songs={[{ slug, title: song.title }]} info={info} jobs={jobs} onClose={() => setSeparateOpen(false)} />
      )}
      {exportOpen && run && (
        <ExportDialog
          slug={slug}
          run={run}
          mixer={mixer}
          duration={run.audio_seconds ?? song.duration ?? 0}
          loop={practice.loop}
          transpose={practice.transpose}
          speed={practice.speed}
          onClose={() => setExportOpen(false)}
        />
      )}
    </div>
  );
}

function BackLink() {
  return (
    <a className="button back" href="#/" title="Back to the library">
      ‹ Library
    </a>
  );
}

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
};

function Mixdesk({ slug, run, analysis, analysing, findingChords, canAnalyse, onAnalysisChanged, mixer, setMixer, practice, setPractice, onExport, jobs, live, handoff }: MixdeskProps) {
  const [rollFocus, setRollFocus] = useState<{ stem: string; n: number } | null>(null); // a lane's 🎹 button
  const [stemsOpen, toggleStems] = usePanel("stems");
  const playerRef = useRef<Player | null>(null);
  const [loadedStems, setLoadedStems] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [peaks, setPeaks] = useState<Record<string, Float32Array>>({});
  const [duration, setDuration] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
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
  const [view, setView] = useState<View>({ start: 0, end: 0 }); // the part of the song on screen
  const [follow, setFollow] = useState(true); // keep the playhead on screen while playing
  const lanesRef = useRef<HTMLDivElement>(null);
  // What plays: the stems, with the parts of a stem that's split further in its place.
  const tracks = useMemo(() => playingTracks(run, mixer), [run, mixer.split]); // eslint-disable-line react-hooks/exhaustive-deps
  const rows = useMemo(() => mixerRows(run, mixer), [run, mixer.split]); // eslint-disable-line react-hooks/exhaustive-deps
  const allLoaded = tracks.every((t) => loadedStems.includes(t));
  const [splitOpen, setSplitOpen] = useState<Group | null>(null);
  const [sumPeaks, setSumPeaks] = useState<Record<string, Float32Array>>({}); // a split group's own waveform
  const splitJob = jobs.find((j) => j.slug === slug && j.kind === "split" && (j.state === "queued" || j.state === "running"));
  const splitFailed = [...jobs].reverse().find((j) => j.slug === slug && j.kind === "split");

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
          setDuration(player.duration);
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
        setPosition(p.heardPosition); // what you hear, not what's queued for the speakers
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
  useEffect(() => {
    if (duration) setView({ start: 0, end: duration });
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
  const zoomFit = useCallback(() => duration && setView({ start: 0, end: duration }), [duration]);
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
      onTimeWheel(e, e.clientX - r.left - CONTROLS_WIDTH, r.width - CONTROLS_WIDTH);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [onTimeWheel]);

  // While playing, turn the page when the playhead reaches the edge of the view.
  useEffect(() => {
    if (!playing || !follow || !zoomed) return;
    if (position > view.end - span * 0.02 || position < view.start) panTo(position - span * 0.05);
  }, [position, playing, follow, zoomed, view.start, view.end, span, panTo]);

  const setSpeed = useCallback(
    (speed: number) => setPractice((p) => ({ ...p, speed: Math.round(Math.max(0.5, Math.min(1.2, speed)) * 100) / 100 })),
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
      } else if (key === "e") onExport();
      else if (key === "l") setPractice((s) => ({ ...s, loop_on: !s.loop_on && !!s.loop }));
      else if (key === "a") setLoopPoint("start");
      else if (key === "b") setLoopPoint("end");
      else if (key === "c") setPractice((s) => ({ ...s, click_on: !s.click_on }));
      else if (e.key === "+" || e.key === "=") zoomIn();
      else if (e.key === "-" || e.key === "_") zoomOut();
      else if (e.key === "0") zoomFit();
      else if (e.key === ",") setTranspose(practice.transpose - 1);
      else if (e.key === ".") setTranspose(practice.transpose + 1);
      else if (e.key === "[") setSpeed(practice.speed - 0.05);
      else if (e.key === "]") setSpeed(practice.speed + 0.05);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [togglePlay, seek, onExport, setPractice, setLoopPoint, setSpeed, setTranspose, zoomIn, zoomOut, zoomFit, practice.speed, practice.transpose, practice.loop, practice.loop_on]);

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
  const vfrac = (t: number) => (t - view.start) / span; // where a time is on screen (0..1)
  const clamp01 = (x: number) => Math.max(0, Math.min(1, x));
  const shownLoop = dragLoop ?? practice.loop;
  const playheadVisible = duration > 0 && position >= view.start && position <= view.end;
  const loopVisible = !!shownLoop && duration > 0 && shownLoop.end > view.start && shownLoop.start < view.end;
  const lanesStyle = {
    "--controls": `${CONTROLS_WIDTH}px`,
    "--pos": clamp01(vfrac(position)),
    "--ls": shownLoop ? clamp01(vfrac(shownLoop.start)) : 0,
    "--le": shownLoop ? clamp01(vfrac(shownLoop.end)) : 0,
  } as CSSProperties;
  const barBeat = grid ? whereInBar(grid.beats, grid.numbers, grid.downbeats, position) : null;
  const chordIdx = grid ? grid.chords.findIndex((c) => position >= c.start && position < c.end) : -1;
  const nowChord = chordIdx >= 0 ? grid!.chords[chordIdx] : null;
  const nextChord = grid ? grid.chords.slice(chordIdx + 1).find((c) => c.chord !== "N" && c.chord !== nowChord?.chord) : null;
  const loopBars =
    grid && practice.loop ? grid.downbeats.filter((d) => d >= practice.loop!.start - 0.01 && d < practice.loop!.end - 0.01).length : 0;

  // The chord finder, at the left of each chord row (the lanes' and the piano roll's).
  const chordsControl = analysis ? (
    <ChordsFrom
      analysis={analysis}
      slug={slug}
      busy={findingChords}
      canRun={canAnalyse && !analysing}
      onChanged={onAnalysisChanged}
      compact
    />
  ) : (
    "Chords"
  );

  return (
    <>
      <InfoStrip
        analysis={analysis}
        tempo={metre?.tempo ?? null}
        metreLabel={practice.metre && analysis?.metres?.[practice.metre] ? practice.metre : analysis?.metre ?? null}
        onMetre={(m) => setPractice((p) => ({ ...p, metre: m === analysis?.metre ? null : m }))}
        transpose={practice.transpose}
        analysing={analysing}
        findingChords={findingChords}
        canAnalyse={canAnalyse}
        onChordsChanged={onAnalysisChanged}
        chordsElsewhere={!!grid && grid.chords.length > 0}
        speed={practice.speed}
        slug={slug}
        nowChord={nowChord?.chord !== "N" ? nowChord?.chord : undefined}
        nextChord={nextChord?.chord}
      />

      <div className="transport">
        <button className="icon" title="Back to start, or the loop start (Home)" onClick={() => seek(practice.loop_on && practice.loop ? practice.loop.start : 0)} disabled={!allLoaded}>
          <Icon name="start" />
        </button>
        <button className="icon play" title="Play / pause (Space)" onClick={togglePlay} disabled={!allLoaded}>
          {playing ? <Icon name="pause" /> : <Icon name="play" />}
        </button>
        <div className="clock">
          <div>
            {formatTime(position, true)} <span className="muted">/ {formatTime(duration, true)}</span>
          </div>
          {barBeat && (
            <div className="barbeat muted">
              bar {barBeat.bar} · beat {barBeat.beat}
            </div>
          )}
        </div>

        <div className="tgroup">
          <button
            className={`toggle-btn ${practice.loop_on ? "on" : ""}`}
            disabled={!practice.loop}
            title="Loop on/off (L). Drag on the ruler to set it."
            onClick={() => setPractice((s) => ({ ...s, loop_on: !s.loop_on }))}
          >
            Loop
          </button>
          <button className="small" title="Loop start at the playhead (A)" onClick={() => setLoopPoint("start")} disabled={!allLoaded}>
            A
          </button>
          <button className="small" title="Loop end at the playhead (B)" onClick={() => setLoopPoint("end")} disabled={!allLoaded}>
            B
          </button>
          <select
            value={practice.snap}
            title="What the loop snaps to (hold Shift while dragging for no snap)"
            disabled={!grid}
            onChange={(e) => setPractice((s) => ({ ...s, snap: e.target.value as PracticeSettings["snap"] }))}
          >
            <option value="bar">Snap: bar</option>
            <option value="beat">Snap: beat</option>
            <option value="off">Snap: off</option>
          </select>
          {practice.loop && (
            <span className="muted small-text">
              {formatTime(practice.loop.start, true)}–{formatTime(practice.loop.end, true)}
              {loopBars ? ` · ${loopBars} bar${loopBars > 1 ? "s" : ""}` : ""}
            </span>
          )}
        </div>

        <div className="tgroup">
          <span className="muted">Speed</span>
          <input
            type="range"
            min={50}
            max={120}
            step={1}
            value={Math.round(practice.speed * 100)}
            onChange={(e) => setSpeed(Number(e.target.value) / 100)}
            onDoubleClick={() => setSpeed(1)}
            title="Playback speed, pitch unchanged ([ and ] keys: 5% steps; double-click: 100%)"
            className="speed"
          />
          <button className={`small ${practice.speed === 1 ? "ghost" : ""}`} onClick={() => setSpeed(1)} title="Back to 100%">
            {Math.round(practice.speed * 100)}%
          </button>
          {practice.speed !== 1 && (
            <button className="small reset-btn" onClick={() => setSpeed(1)} title="Back to 100% (normal speed)">
              ↺ Reset
            </button>
          )}
        </div>

        <div className="tgroup" title="Key change in semitones; the key and chords follow (, and . keys)">
          <span className="muted">Key</span>
          <button className="small" onClick={() => setTranspose(practice.transpose - 1)} disabled={practice.transpose <= -6}>
            −
          </button>
          <button
            className={`small ${practice.transpose === 0 ? "ghost" : "accent-btn"}`}
            onClick={() => setTranspose(0)}
            title="Back to the original key"
          >
            {semitoneLabel(practice.transpose)}
          </button>
          <button className="small" onClick={() => setTranspose(practice.transpose + 1)} disabled={practice.transpose >= 6}>
            +
          </button>
          {practice.transpose !== 0 && (
            <button
              className="small reset-btn"
              onClick={() => setTranspose(0)}
              title={`Back to the original key${analysis ? ` (${analysis.key.name})` : ""}`}
            >
              ↺ Original{analysis ? ` (${analysis.key.name})` : ""}
            </button>
          )}
          <details className="pitch-opts">
            <summary className="small" title="Key change options">⚙</summary>
            <div className="pitch-menu">
              <label title="On key changes, voices and instruments keep their natural colour instead of going darker (down) or thinner (up). Like Elastique's formant setting.">
                <input type="checkbox" checked={keepTone} onChange={() => changePitchOption({ keep_tone: !keepTone })} />
                <span>
                  <strong>Keep tone</strong>
                  <small>voices keep their natural colour</small>
                </span>
              </label>
              {run.stems.includes("drums") && (
                <label title="Key changes leave the drums at their own pitch, so cymbals and snare stay bright (speed changes still apply).">
                  <input
                    type="checkbox"
                    checked={drumsKeepPitch}
                    onChange={() => changePitchOption({ drums_keep_pitch: !drumsKeepPitch })}
                  />
                  <span>
                    <strong>Drums keep pitch</strong>
                    <small>key changes skip the drums</small>
                  </span>
                </label>
              )}
              <label title="Key changes are also worked out with Rubber Band's best engine (like Elastique in Reaper). It takes a little while per key (kept for next time); you hear the live version until it's ready, then it switches at the same spot. Exports use it too.">
                <input type="checkbox" checked={hq} onChange={() => changePitchOption({ hq_pitch: !hq })} />
                <span>
                  <strong>High quality</strong>
                  <small>prepares each key with Rubber Band (takes a moment)</small>
                </span>
              </label>
            </div>
          </details>
          {hq && practice.transpose !== 0 && hqState && (
            <span
              className={`muted small-text ${hqState === "failed" || (hqState === "preparing" && pitchJobFailed) ? "error" : ""}`}
              title="High-quality key change (Rubber Band)"
            >
              {hqState === "ready"
                ? "HQ ✓"
                : hqState === "failed" || (hqState === "preparing" && pitchJobFailed)
                  ? "HQ failed (live version playing)"
                  : "HQ preparing…"}
            </span>
          )}
        </div>

        <div className="tgroup">
          <button
            className={`toggle-btn ${practice.click_on ? "on" : ""}`}
            disabled={!grid}
            title="Click on the detected beats (C)"
            onClick={() => setPractice((s) => ({ ...s, click_on: !s.click_on }))}
          >
            Click
          </button>
          <input
            type="range"
            min={-40}
            max={6}
            step={1}
            value={practice.click_db}
            disabled={!grid}
            onChange={(e) => setPractice((s) => ({ ...s, click_db: Number(e.target.value) }))}
            title="Click volume"
            className="click-vol"
          />
        </div>

        <div className="spacer" />
        <label className="master">
          <span>Master</span>
          <input
            type="range"
            min={-60}
            max={6}
            step={0.5}
            value={mixer.master_db}
            onChange={(e) => setMixer((m) => ({ ...m, master_db: Number(e.target.value) }))}
            onDoubleClick={() => setMixer((m) => ({ ...m, master_db: 0 }))}
          />
          <span className="db">{dbLabel(mixer.master_db)}</span>
        </label>
        <button className="small ghost" onClick={() => setMixer((m) => ({ master_db: 0, stems: {}, split: m.split }))} title="All faders to 0 dB, centre, no mute/solo">
          Reset mixer
        </button>
      </div>

      {loadError && <div className="banner error">{loadError}</div>}
      {splitFailed?.state === "failed" && !splitJob && (
        <div className="banner error">
          Splitting the {splitFailed.stems?.[0]} didn't work: {splitFailed.error}
        </div>
      )}

      <div className="panel-title">
        <button className="panel-toggle" onClick={toggleStems} title={stemsOpen ? "Fold up the stems" : "Show the stems"}>
          {stemsOpen ? "▾" : "▸"} Stems
        </button>
        {!stemsOpen && <span className="muted small-text">{tracks.length} stems · the transport above still plays them</span>}
      </div>
      <div className={`lanes ${stemsOpen ? "" : "collapsed"}`} style={lanesStyle} ref={lanesRef}>
        <div className="lane ruler-row">
          <div className="lane-controls muted small-text">
            {allLoaded ? (
              <div className="zoom">
                <span>{grid ? "Bars" : "Time"}</span>
                <div className="spacer" />
                <button className="zb" title="Zoom out (−)" onClick={zoomOut} disabled={!zoomed}>
                  −
                </button>
                <button className="zb" title="Zoom in (+). Also: pinch, or Cmd+scroll" onClick={zoomIn} disabled={span <= MIN_VIEW_SECONDS + 0.01}>
                  +
                </button>
                <button className="zb fit" title="Whole song (0)" onClick={zoomFit} disabled={!zoomed}>
                  Fit
                </button>
                {zoomed && <span className="zoom-level">×{Math.round(duration / span)}</span>}
              </div>
            ) : (
              `Loading stems ${loadedStems.length}/${tracks.length}…`
            )}
          </div>
          <Ruler
            duration={duration}
            view={view}
            downbeats={grid ? grid.downbeats : null}
            snap={snap}
            onSeek={seek}
            onLoopDrag={setDragLoop}
            onLoopSet={(loop) => setPractice((s) => ({ ...s, loop, loop_on: true }))}
          />
        </div>
        {grid && grid.chords.length > 0 && (
          <div className="lane chord-row">
            <div className="lane-controls muted small-text">{chordsControl}</div>
            <ChordStrip segments={grid.chords} view={view} position={position} onSeek={seek} />
          </div>
        )}
        {rows.map(({ track: stem, type }) => {
          const st = settings(stem);
          const group = (Object.keys(GROUPS) as Group[]).find((g) => (type === "group" ? g === stem : GROUPS[g].of.includes(stem)));
          const canSplit = type === "stem" && group && GROUPS[group].of.every((s) => run.stems.includes(s));
          const folded = stem === "keys-rest" ? (run.splits.keys?.folded ?? []) : [];
          const on = type === "group" ? tracks.some((t) => groupOf(t) === stem && heardTracks.has(t)) : heardTracks.has(stem);
          return (
            <div key={`${type}-${stem}`} className={`lane ${type} ${on ? "" : "off"}`} style={{ "--c": stemColour(stem) } as CSSProperties}>
              <div className="lane-controls">
                <div className="lane-name">
                  <span
                    className="lane-label"
                    title={folded.length ? `Almost nothing was found for ${folded.map(fullName).join(" and ")}, so it's in here.` : undefined}
                  >
                    {shortName(stem)}
                    {folded.length > 0 && <small> + {folded.map(shortName).join(", ").toLowerCase()}</small>}
                  </span>
                  {type !== "part" && group && splitJob?.stems?.[0] === group ? (
                    (type === "group" || stem === GROUPS[group].of[0]) && (
                      <span className="muted small-text" title={splitJob.message}>
                        {splitJob.state === "queued" ? "Waiting…" : `Splitting ${Math.round(splitJob.progress * 100)}%`}
                      </span>
                    )
                  ) : type === "group" && group ? (
                    <>
                      <button
                        className="small split-btn"
                        title={`Back to ${GROUPS[group].of.join(" and ")} (the parts are kept, so splitting again is instant)`}
                        onClick={() => setMixer((m) => ({ ...m, split: (m.split ?? []).filter((x) => x !== group) }))}
                      >
                        Join
                      </button>
                      {group === "keys" && (
                        <button className="small split-btn" title="Look for other instruments" onClick={() => setSplitOpen(group)}>
                          Change
                        </button>
                      )}
                    </>
                  ) : canSplit ? (
                    <button
                      className="small split-btn"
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
                </div>
                <div className="ms">
                  {stem !== "drums" && type !== "group" && (
                    <button
                      className="toggle roll"
                      title={`Show the ${fullName(stem)} notes in the piano roll (below)`}
                      onClick={(e) => {
                        setRollFocus((f) => ({ stem, n: (f?.n ?? 0) + 1 }));
                        e.currentTarget.blur();
                      }}
                    >
                      🎹
                    </button>
                  )}
                  <button
                    className={`toggle mute ${st.mute ? "on" : ""}`}
                    title="Mute"
                    onClick={(e) => {
                      update(stem, { mute: !st.mute });
                      e.currentTarget.blur();
                    }}
                  >
                    M
                  </button>
                  <button
                    className={`toggle solo ${st.solo ? "on" : ""}`}
                    title="Solo (alt-click: solo only this one)"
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
                <label className="fader" title="Volume (double-click: 0 dB)">
                  <input
                    type="range"
                    min={-60}
                    max={6}
                    step={0.5}
                    value={st.volume_db}
                    onChange={(e) => update(stem, { volume_db: Number(e.target.value) })}
                    onDoubleClick={() => update(stem, { volume_db: 0 })}
                  />
                  <span className="db">{dbLabel(st.volume_db)}</span>
                </label>
                <label className="pan" title="Pan (double-click: centre)">
                  <input
                    type="range"
                    min={-1}
                    max={1}
                    step={0.02}
                    value={st.pan}
                    onChange={(e) => update(stem, { pan: Number(e.target.value) })}
                    onDoubleClick={() => update(stem, { pan: 0 })}
                  />
                  <span className="db">{panLabel(st.pan)}</span>
                </label>
              </div>
              <Waveform
                peaks={type === "group" ? sumPeaks[stem] : peaks[stem]}
                duration={duration}
                view={view}
                colour={stemColour(stem)}
                dim={!on}
                grid={lineGrid}
                onSeek={seek}
              />
            </div>
          );
        })}
        {loopVisible && <div className={`loop-region ${practice.loop_on || dragLoop ? "on" : ""}`} />}
        {playheadVisible && <div className="playhead" />}
      </div>

      {zoomed && (
        <div className="scroller">
          <div style={{ width: CONTROLS_WIDTH }} className="muted small-text">
            {formatTime(view.start)}–{formatTime(view.end)}
            {!follow && playing && (
              <button className="small ghost" onClick={() => setFollow(true)} title="Keep the playhead on screen">
                Follow
              </button>
            )}
          </div>
          <input
            type="range"
            min={0}
            max={Math.max(0, duration - span)}
            step={0.01}
            value={view.start}
            onChange={(e) => {
              setFollow(false);
              panTo(Number(e.target.value));
            }}
            title="Move along the song"
          />
        </div>
      )}

      <PianoRoll
        slug={slug}
        jobs={jobs}
        stems={tracks}
        view={view}
        duration={duration}
        position={position}
        grid={grid}
        chords={grid?.chords}
        keyName={analysis ? transposeKey(analysis.key.name, practice.transpose) : null}
        transpose={practice.transpose}
        controlsWidth={CONTROLS_WIDTH}
        onSeek={seek}
        onTimeWheel={onTimeWheel}
        onHearNotes={hearNotes}
        chordsControl={chordsControl}
        focus={rollFocus}
      />

      {analysis && (
        <ScorePanel
          slug={slug}
          jobs={jobs}
          stems={tracks}
          position={position}
          offset={run.start || 0}
          transpose={practice.transpose}
          metre={practice.metre}
          onSeek={seek}
        />
      )}

      {analysis && (
        <CifraPanel
          slug={slug}
          jobs={jobs}
          chords={analysis?.chords}
          position={position}
          offset={run.start || 0}
          transpose={practice.transpose}
          capo={practice.capo}
          setCapo={(n) => setPractice((p) => ({ ...p, capo: n }))}
          onSeek={seek}
        />
      )}

      {splitOpen && <SplitDialog slug={slug} run={run} group={splitOpen} onClose={() => setSplitOpen(null)} />}

      <footer className="song-footer muted small-text">
        <RunDetails run={run} />
        {memory > 0 && <span>Audio in browser memory: {Math.round(memory / 1e6)} MB</span>}
        {latency > 0 && <span title="The display is delayed by this much so it matches what you hear">Output delay: {latency} ms</span>}
        <span>Space play · Home start · ← → 5 s · drag ruler = loop · L loop · A/B loop points · [ ] speed · , . key · C click · + − 0 zoom · E export</span>
      </footer>
    </>
  );
}

function InfoStrip({
  analysis,
  tempo,
  metreLabel,
  onMetre,
  transpose,
  analysing,
  findingChords,
  canAnalyse,
  onChordsChanged,
  chordsElsewhere,
  speed,
  slug,
  nowChord,
  nextChord,
}: {
  analysis: Analysis | null;
  tempo: Analysis["tempo"];
  metreLabel: string | null;
  onMetre: (label: string) => void;
  transpose: number;
  analysing: boolean;
  findingChords: boolean;
  canAnalyse: boolean;
  onChordsChanged: () => void;
  chordsElsewhere: boolean; // the chord rows show the chord finder, so the strip doesn't
  speed: number;
  slug: string;
  nowChord?: string;
  nextChord?: string;
}) {
  if (!analysis) {
    return (
      <div className="info-strip">
        {analysing ? (
          <span className="muted">Analysing beats, key and chords…</span>
        ) : (
          <>
            <span className="muted">Not analysed yet (BPM, key, chords).</span>
            <button className="small" disabled={!canAnalyse} onClick={() => api.analyse([slug])}>
              Analyse
            </button>
          </>
        )}
      </div>
    );
  }
  const t = tempo;
  const k = analysis.key;
  const metres = analysis.metres ? Object.keys(analysis.metres) : [];
  const note = metreLabel && analysis.metres?.[metreLabel]?.note;
  return (
    <div className="info-strip">
      {t && (
        <div className="info">
          <span className="label">BPM</span>
          <strong>{Math.round(t.bpm)}</strong>
          {speed !== 1 && <span className="muted"> → {Math.round(t.bpm * speed)} at {Math.round(speed * 100)}%</span>}
          {!t.steady && (
            <span className="muted small-text" title="The tempo moves during the song">
              {" "}
              (drifts {Math.round(t.min_bpm)}–{Math.round(t.max_bpm)})
            </span>
          )}
        </div>
      )}
      {t && (
        <div className="info" title={note || undefined}>
          <span className="label">Time</span>
          {metres.length > 1 ? (
            <select
              className="metre"
              value={metreLabel ?? t.time_signature}
              onChange={(e) => onMetre(e.target.value)}
              title="Detected time signature. Change it if it's wrong: the bars, click and loop snap follow."
            >
              {metres.map((m) => (
                <option key={m} value={m}>
                  {m}
                  {m === analysis.metre ? " (detected)" : ""}
                </option>
              ))}
            </select>
          ) : (
            <strong>{t.time_signature}</strong>
          )}
          {note && <span className="muted small-text">{note.split(";")[0]}</span>}
        </div>
      )}
      <div className="info" title={`Found from ${k.source}`}>
        <span className="label">Key</span>
        <strong className={transpose ? "accent" : ""}>{transposeKey(k.name, transpose)}</strong>
        {transpose !== 0 && (
          <span className="muted small-text">
            ({semitoneLabel(transpose)} from {k.name})
          </span>
        )}
        {transpose === 0 && k.confidence < 0.5 && <span className="muted small-text"> (or {k.alternative})</span>}
      </div>
      {nowChord && (
        <div className="info chord-now">
          <span className="label">Chord</span>
          <strong>{nowChord}</strong>
          {nextChord && <span className="muted"> → {nextChord}</span>}
        </div>
      )}
      {!chordsElsewhere && (
        <ChordsFrom
          analysis={analysis}
          slug={slug}
          busy={findingChords}
          canRun={canAnalyse && !analysing}
          onChanged={onChordsChanged}
        />
      )}
      <div className="spacer" />
      <button className="small ghost" disabled={!canAnalyse || analysing} onClick={() => api.analyse([slug])} title="Run the analysis again">
        {analysing ? "Analysing…" : "Re-analyse"}
      </button>
    </div>
  );
}

/** Which chord finder's chords to use; for songs analysed before the trained finders, a button to run them. */
function ChordsFrom({
  analysis,
  slug,
  busy,
  canRun,
  onChanged,
  compact = false,
}: {
  analysis: Analysis;
  slug: string;
  busy: boolean;
  canRun: boolean;
  onChanged: () => void;
  compact?: boolean; // on a chord row: smaller, shorter button text
}) {
  const [error, setError] = useState("");
  const sets = analysis.chord_sets ?? {};
  const available = CHORD_ENGINES.filter(([id]) => sets[id]);
  // Finders this song hasn't had yet (analysed before they existed, or one failed): offer to run them.
  const missing = CHORD_ENGINES.filter(([id]) => id !== "v1" && !sets[id]);
  if (busy) return <span className="muted small-text">{compact ? "Finding chords…" : "Finding chords with the trained models…"}</span>;
  const current = analysis.chord_engine ?? "v1";
  return (
    <div
      className={compact ? "chords-from compact" : "info chords-from"}
      title={analysis.chords?.method ? `Chords: ${analysis.chords.method}` : undefined}
    >
      <span className="label">Chords</span>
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
          title="Which chord finder to use. Original: chord shapes on the separated stems. Original + notes: the same, helped by the piano and bass notes. Jiang: trained model, most chord types (sus, 7ths, 9ths, slash chords). BTC: trained model, no slash chords. The chord strip and the cifra follow (a cifra edited by hand keeps its chords until you press Rebuild)."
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
          title={`Find the chords with ${missing.map(([, l]) => l).join(", ")}. Original + notes finds the piano and bass notes first if needed; the trained models download the first time (about 40 MB). Beats, key and stems stay as they are.`}
        >
          {compact ? "+ finders" : missing.length > 1 ? "Try the other chord finders" : `Add ${missing[0][1]}`}
        </button>
      )}
      {error && (
        <span className="error small-text" title={error}>
          {compact ? "!" : error}
        </span>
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

function RunDetails({ run }: { run: Run }) {
  const parts = [];
  if (run.device_name) parts.push(`Separated on ${run.device_name}`);
  if (run.separate_seconds) parts.push(`in ${formatDuration(run.separate_seconds)}`);
  if (run.residual_db != null) parts.push(`stems add back within ${run.residual_db} dB`);
  return <span>{parts.join(" ")}</span>;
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

function Icon({ name }: { name: "play" | "pause" | "start" }) {
  const paths = {
    play: "M7 4.5v15l12.5-7.5z",
    pause: "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z",
    start: "M5 4.5h2.5v15H5zM19.5 4.5v15L8.5 12z",
  };
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
      <path d={paths[name]} fill="currentColor" />
    </svg>
  );
}
