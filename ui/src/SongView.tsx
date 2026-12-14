import { useCallback, useEffect, useRef, useState, type CSSProperties, type Dispatch, type SetStateAction } from "react";
import {
  api,
  defaultStemSettings,
  formatDuration,
  formatTime,
  stemColour,
  type EngineInfo,
  type Job,
  type Mixer,
  type Run,
  type Song,
  type StemSettings,
} from "./api";
import ExportDialog from "./ExportDialog";
import { Player, computePeaks, dbToGain } from "./player";
import SeparateDialog, { JobProgress } from "./SeparateDialog";
import { activeJob } from "./useJobs";
import Waveform, { TimeRuler } from "./Waveform";

const CONTROLS_WIDTH = 300; // px: the mixer strip on the left of each lane

type Props = { slug: string; info: EngineInfo | null; jobs: Job[] };

export default function SongView({ slug, info, jobs }: Props) {
  const [song, setSong] = useState<Song | null>(null);
  const [error, setError] = useState("");
  const [runName, setRunName] = useState<string | null>(null);
  const [mixer, setMixer] = useState<Mixer>({ master_db: 0, stems: {} });
  const [separateOpen, setSeparateOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);

  const reload = useCallback(() => {
    api
      .song(slug)
      .then((s) => {
        setSong(s);
        setRunName(s.run);
        setMixer({ master_db: 0, stems: {}, ...(s.project?.mixer ?? {}) });
      })
      .catch((e) => setError(String(e.message ?? e)));
  }, [slug]);
  useEffect(reload, [reload]);

  // A separation of this song just finished: load the new stems.
  const doneForSong = jobs.filter((j) => j.slug === slug && j.state === "done").length;
  useEffect(() => {
    if (doneForSong) reload();
  }, [doneForSong, reload]);

  const job = activeJob(jobs, slug);
  const run = song?.runs.find((r) => r.name === runName) ?? null;

  // --- save mixer changes (shortly after the last change) -------------------
  const firstMixer = useRef(true);
  useEffect(() => {
    if (firstMixer.current || !song) {
      firstMixer.current = !song;
      return;
    }
    const t = setTimeout(() => api.saveProject(slug, { mixer }).catch(() => {}), 400);
    return () => clearTimeout(t);
  }, [mixer, slug, song]);

  function chooseRun(name: string) {
    setRunName(name);
    void api.saveProject(slug, { run: name });
  }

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
        <button disabled={!!job} onClick={() => setSeparateOpen(true)}>
          {song.runs.length ? "Separate again…" : "Separate…"}
        </button>
        {run && (
          <button className="primary" onClick={() => setExportOpen(true)}>
            Export…
          </button>
        )}
      </header>

      {job && <JobProgress job={job} showTitle={false} />}

      {run ? (
        <Mixdesk key={run.name} slug={slug} run={run} mixer={mixer} setMixer={setMixer} onExport={() => setExportOpen(true)} />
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
        <ExportDialog slug={slug} run={run} mixer={mixer} duration={run.audio_seconds ?? song.duration ?? 0} onClose={() => setExportOpen(false)} />
      )}
    </div>
  );
}

function BackLink() {
  return (
    <a className="back" href="#/" title="Library">
      ‹ Library
    </a>
  );
}

function runLabel(r: Run): string {
  if (!r.excerpt) return `${r.model_name}`;
  const m = r.name.match(/__excerpt-([\d.]+)s-([\d.]+)s/);
  return `${r.model_name} — test excerpt${m ? ` (${m[2]} s from ${m[1]} s)` : ""}`;
}

// --- the player + mixer for one run ----------------------------------------------------------
type MixdeskProps = {
  slug: string;
  run: Run;
  mixer: Mixer;
  setMixer: Dispatch<SetStateAction<Mixer>>;
  onExport: () => void;
};

function Mixdesk({ slug, run, mixer, setMixer, onExport }: MixdeskProps) {
  const playerRef = useRef<Player | null>(null);
  const [loadedStems, setLoadedStems] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [peaks, setPeaks] = useState<Record<string, Float32Array>>({});
  const [duration, setDuration] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
  const [memory, setMemory] = useState(0);
  const allLoaded = loadedStems.length === run.stems.length;

  // Load every stem of this run (in parallel). Reloads only if the run itself changed on disk.
  const stemsKey = run.stems.join(",");
  useEffect(() => {
    const player = new Player(run.sample_rate);
    playerRef.current = player;
    const abort = new AbortController();
    setLoadedStems([]);
    setPeaks({});
    setLoadError("");
    for (const stem of run.stems) {
      const urls = [api.stemUrl(slug, run.name, stem, "flac"), api.stemUrl(slug, run.name, stem, "wav")];
      player
        .load(stem, urls, abort.signal)
        .then(() => {
          if (abort.signal.aborted) return;
          const buf = player.buffer(stem)!;
          setPeaks((p) => ({ ...p, [stem]: computePeaks(buf) }));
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
  }, [slug, run.name, run.finished_at, stemsKey]);

  // Mixer -> audio. Mute/solo as on a console: if anything is soloed, only soloed stems play.
  const settings = useCallback((stem: string): StemSettings => ({ ...defaultStemSettings(), ...mixer.stems[stem] }), [mixer]);
  const anySolo = run.stems.some((s) => settings(s).solo);
  const audible = useCallback(
    (stem: string) => (anySolo ? settings(stem).solo : !settings(stem).mute),
    [anySolo, settings],
  );
  useEffect(() => {
    const player = playerRef.current;
    if (!player) return;
    const undo = dbToGain(-run.gain_db); // the stems were turned down to avoid clipping when written
    for (const stem of run.stems) {
      const st = settings(stem);
      player.setChannel(stem, audible(stem) ? dbToGain(st.volume_db) * undo : 0, st.pan);
    }
    player.setMaster(dbToGain(mixer.master_db));
  }, [mixer, run, loadedStems, settings, audible]);

  // Playhead: follow the audio clock while playing.
  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const p = playerRef.current;
      if (p) {
        setPosition(p.position);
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
    playerRef.current?.seek(t);
    setPosition(playerRef.current?.position ?? t);
  }, []);

  // Keyboard: space = play/pause, Home or Enter = back to start, arrows = 5 s.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest(".modal") || ["TEXTAREA", "SELECT"].includes(t.tagName)) return;
      if (t.tagName === "INPUT" && !["range", "checkbox"].includes((t as HTMLInputElement).type)) return;
      const p = playerRef.current;
      if (e.code === "Space") {
        e.preventDefault();
        togglePlay();
      } else if (e.code === "Home" || e.code === "Enter") {
        e.preventDefault();
        seek(0);
      } else if ((e.code === "ArrowLeft" || e.code === "ArrowRight") && t.tagName !== "INPUT" && p) {
        e.preventDefault();
        seek(p.position + (e.code === "ArrowLeft" ? -5 : 5));
      } else if (e.key === "e" && !e.metaKey && !e.ctrlKey) {
        onExport();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [togglePlay, seek, onExport]);

  const update = (stem: string, change: Partial<StemSettings>) =>
    setMixer((m) => ({ ...m, stems: { ...m.stems, [stem]: { ...defaultStemSettings(), ...m.stems[stem], ...change } } }));

  const resetMixer = () => setMixer({ master_db: 0, stems: {} });

  const frac = duration ? position / duration : 0;
  const lanesStyle = { "--controls": `${CONTROLS_WIDTH}px`, "--pos": frac } as CSSProperties;

  return (
    <>
      <div className="transport">
        <button className="icon" title="Back to start (Home)" onClick={() => seek(0)} disabled={!allLoaded}>
          <Icon name="start" />
        </button>
        <button className="icon play" title="Play / pause (Space)" onClick={togglePlay} disabled={!allLoaded}>
          {playing ? <Icon name="pause" /> : <Icon name="play" />}
        </button>
        <div className="clock">
          {formatTime(position, true)} <span className="muted">/ {formatTime(duration, true)}</span>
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
        <button className="small ghost" onClick={resetMixer} title="All faders to 0 dB, centre, no mute/solo">
          Reset mixer
        </button>
      </div>

      {loadError && <div className="banner error">{loadError}</div>}

      <div className="lanes" style={lanesStyle}>
        <div className="lane ruler-row">
          <div className="lane-controls muted small-text">{allLoaded ? "" : `Loading stems ${loadedStems.length}/${run.stems.length}…`}</div>
          <TimeRuler duration={duration} onSeek={(f) => seek(f * duration)} />
        </div>
        {run.stems.map((stem) => {
          const st = settings(stem);
          const on = audible(stem);
          return (
            <div key={stem} className={`lane ${on ? "" : "off"}`} style={{ "--c": stemColour(stem) } as CSSProperties}>
              <div className="lane-controls">
                <div className="lane-name">{stem}</div>
                <div className="ms">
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
                          for (const s of run.stems) stems[s] = { ...defaultStemSettings(), ...stems[s], solo: s === stem };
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
              <Waveform peaks={peaks[stem]} colour={stemColour(stem)} dim={!on} onSeek={(f) => seek(f * duration)} />
            </div>
          );
        })}
        {duration > 0 && <div className="playhead" />}
      </div>

      <footer className="song-footer muted small-text">
        <RunDetails run={run} />
        {memory > 0 && <span>Audio in browser memory: {Math.round(memory / 1e6)} MB</span>}
        <span>Space play/pause · Home back to start · ← → 5 s · E export</span>
      </footer>
    </>
  );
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
