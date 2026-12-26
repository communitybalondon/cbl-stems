import { useMemo, useState, type CSSProperties } from "react";
import { api, formatDuration, stemColour, type EngineInfo, type Job } from "./api";

type Props = {
  songs: { slug: string; title: string }[];
  info: EngineInfo | null;
  jobs: Job[];
  onClose: () => void;
};

// Pick a model, device and stems, start the job, then follow its progress here.
export default function SeparateDialog({ songs, info, jobs, onClose }: Props) {
  const usable = info?.models.filter((m) => m.installed || m.can_download) ?? [];
  const firstChoice = usable.find((m) => m.id === info?.default_model) ?? usable.find((m) => m.installed) ?? usable[0];
  const [modelId, setModelId] = useState(firstChoice?.id ?? "");
  const [device, setDevice] = useState(info?.device_setting ?? "auto");
  const model = info?.models.find((m) => m.id === modelId);
  const [unticked, setUnticked] = useState<Set<string>>(new Set());
  const [jobIds, setJobIds] = useState<number[] | null>(null);
  const [findNotes, setFindNotes] = useState(false);
  const [error, setError] = useState("");

  // The jobs started here, plus the analysis that follows each separation.
  const myJobs = useMemo(() => {
    if (!jobIds) return [];
    const mine = jobs.filter((j) => jobIds.includes(j.id));
    const first = Math.min(...jobIds);
    const followUps = jobs.filter(
      (j) =>
        ((j.kind === "analyse" || (findNotes && j.kind === "notes")) && j.id > first && songs.some((s) => s.slug === j.slug)) ||
        (j.kind === "download" && j.model_id === modelId && j.id >= first - 1),
    );
    return [...mine, ...followUps];
  }, [jobs, jobIds, songs, findNotes]);
  const autoName = info?.devices.find((d) => d.id === info.auto_device)?.name ?? "";

  async function start() {
    if (!model) return;
    setError("");
    const keep = model.stems.filter((s) => !unticked.has(s));
    try {
      const res = await api.separate(
        songs.map((s) => s.slug),
        model.id,
        device,
        keep.length === model.stems.length ? null : keep,
        findNotes,
      );
      if (res.added.length === 0) setError("Already queued or running.");
      setJobIds(res.added);
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  const toggle = (stem: string) =>
    setUnticked((prev) => {
      const next = new Set(prev);
      if (next.has(stem)) next.delete(stem);
      else next.add(stem);
      return next;
    });

  const title = songs.length === 1 ? songs[0].title : `${songs.length} songs`;
  const allFinished = myJobs.length > 0 && myJobs.every((j) => !["queued", "running"].includes(j.state));

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label="Separate">
        <h2>Separate: {title}</h2>

        {jobIds === null ? (
          <>
            {!info && <p className="muted">Reading the engine…</p>}
            {info && usable.length === 0 && (
              <p className="warning">
                No model is available. Add one on the <a href="#/models">Models</a> screen.
              </p>
            )}
            {info && usable.length > 0 && (
              <>
                <label className="field">
                  <span>Model</span>
                  <select value={modelId} onChange={(e) => setModelId(e.target.value)}>
                    {info.models.map((m) => (
                      <option key={m.id} value={m.id} disabled={!m.installed && !m.can_download}>
                        {m.name}
                        {m.installed ? "" : m.can_download ? ` (downloads first${m.size_mb ? `, ~${m.size_mb} MB` : ""})` : " (not downloaded)"}
                      </option>
                    ))}
                  </select>
                </label>
                {model && !model.installed && (
                  <p className="hint">
                    This model downloads first; the separation starts as soon as it's done. Models are managed on the{" "}
                    <a href="#/models" onClick={onClose}>
                      Models
                    </a>{" "}
                    screen.
                  </p>
                )}
                <label className="field">
                  <span>Device</span>
                  <select value={device} onChange={(e) => setDevice(e.target.value)}>
                    <option value="auto">Automatic ({autoName})</option>
                    {info.devices.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </label>
                {model && (
                  <div className="field">
                    <span>Stems to keep</span>
                    <div className="stem-checks">
                      {model.stems.map((s) => (
                        <label key={s} className="check" style={{ "--c": stemColour(s) } as CSSProperties}>
                          <input type="checkbox" checked={!unticked.has(s)} onChange={() => toggle(s)} />
                          {s}
                        </label>
                      ))}
                    </div>
                  </div>
                )}
                <div className="field">
                  <span>Afterwards</span>
                  <div className="radios">
                    <span>The beats, key and chords are found by themselves.</span>
                    <label className="inline">
                      <input type="checkbox" checked={findNotes} onChange={(e) => setFindNotes(e.target.checked)} /> Find the notes too, for every track
                    </label>
                    <span className="muted small-text">
                      Only needed for the piano roll, scores and MIDI, and it takes longer. You can do it later, for just the tracks you want.
                    </span>
                  </div>
                </div>
                <p className="hint">
                  The whole song is processed either way; unticked stems just aren't saved. On the Apple GPU a
                  5-minute song takes about 2–3 minutes; on the CPU about 10× longer.
                </p>
              </>
            )}
            {error && <p className="error-text">{error}</p>}
            <div className="buttons">
              <button onClick={onClose}>Close</button>
              <button
                className="primary"
                disabled={!model || model.stems.length === unticked.size}
                onClick={start}
              >
                Start
              </button>
            </div>
          </>
        ) : (
          <>
            {myJobs.map((j) => (
              <JobProgress key={j.id} job={j} showTitle={songs.length > 1} />
            ))}
            {error && <p className="error-text">{error}</p>}
            <div className="buttons">
              <button onClick={onClose}>{allFinished ? "Close" : "Close (keeps running)"}</button>
              {/* the song can be opened as soon as the stems exist; analysis fills in while you listen */}
              {songs.length === 1 && myJobs[0]?.state === "done" && (
                <a className="button primary" href={`#/song/${encodeURIComponent(songs[0].slug)}`} onClick={onClose}>
                  Open song
                </a>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export function JobProgress({ job, showTitle = true }: { job: Job; showTitle?: boolean }) {
  const pct = Math.round(job.progress * 100);
  const running = job.state === "running";
  const what = {
    analyse: "Analysing", chords: "Finding chords", pitch: "Preparing high-quality key", lyrics: "Finding lyrics", notes: "Finding notes", separate: "Separating", split: "Splitting", web: "Making the web package",
    download: "Downloading", add_model: "Adding",
  }[job.kind];
  const timed = job.kind === "separate" || job.kind === "split" || job.kind === "web" || job.kind === "download"; // long enough for a time-left estimate
  let status = job.message;
  if (job.state === "queued")
    status = job.message.startsWith("Waiting for the model")
      ? job.message
      : job.kind === "separate"
        ? "Waiting for the job before it"
        : `${what}: queued`;
  if (running && job.progress > 0) {
    status =
      `${job.kind === "separate" ? what : job.message} · ${pct}%` +
      (job.eta_seconds != null && timed ? ` · about ${formatDuration(job.eta_seconds)} left` : "");
  }
  if (job.state === "done")
    status = `${{
      analyse: "Analysed", chords: "Chords found", pitch: "High-quality key ready", lyrics: "Lyrics found", notes: "Notes found", separate: "Separated", split: "Split", web: "Web package made",
      download: "Downloaded", add_model: "Added",
    }[job.kind]} in ${formatDuration(job.elapsed_seconds)}`;
  return (
    <div className={`job job-${job.state}`}>
      <div className="job-line">
        {showTitle && <strong>{job.title}</strong>}
        <span>{status}</span>
        {(job.state === "queued" || running) && (
          <button className="small" onClick={() => api.cancelJob(job.id)}>
            Cancel
          </button>
        )}
      </div>
      {(running || job.state === "done") && (
        <div className="progress">
          <div style={{ width: `${pct}%` }} />
        </div>
      )}
      {job.device_name && <div className="muted small-text">On {job.device_name}</div>}
      {job.state === "failed" && <div className="error-text">{job.error}</div>}
    </div>
  );
}
