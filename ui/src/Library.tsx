import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api, formatDuration, type EngineInfo, type Job, type SearchHit, type Song } from "./api";
import { semitoneLabel, transposeKey } from "./music";
import SeparateDialog, { JobProgress } from "./SeparateDialog";
import { activeJob } from "./useJobs";
import { quitApp } from "./lifecycle";
import { UpdateBanner, useUpdates, VersionButton } from "./Updates";

const ACCEPT = ".wav,.flac,.mp3,.m4a,.aac,.aif,.aiff,.ogg,.opus,.wma,.mp4,.mov,.m4v,.mkv,.webm,.avi";

type Upload = { name: string; progress: number; error?: string };

export default function Library({ info, jobs }: { info: EngineInfo | null; jobs: Job[] }) {
  const [songs, setSongs] = useState<Song[] | null>(null);
  const updates = useUpdates(!!info?.packaged);
  const [error, setError] = useState("");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [separating, setSeparating] = useState<{ slug: string; title: string }[] | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Map<string, SearchHit> | null>(null); // null = no search
  const [renaming, setRenaming] = useState<{ slug: string; title: string } | null>(null);

  // Search titles and lyrics (in the engine), a moment after typing stops.
  useEffect(() => {
    if (!query.trim()) {
      setHits(null);
      return;
    }
    const t = setTimeout(() => {
      api
        .search(query)
        .then((found) => setHits(new Map(found.map((h) => [h.slug, h]))))
        .catch((e) => setError(String(e.message ?? e)));
    }, 200);
    return () => clearTimeout(t);
  }, [query, songs]);

  async function saveTitle() {
    if (!renaming) return;
    const { slug, title } = renaming;
    setRenaming(null);
    if (!title.trim() || title.trim() === songs?.find((s) => s.slug === slug)?.title) return;
    try {
      await api.saveProject(slug, { title: title.trim() });
      refresh();
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  const refresh = useCallback(() => {
    api.songs().then(setSongs).catch((e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(refresh, [refresh]);

  // When a job finishes, the song list changes (new stems): reload it.
  const finishedCount = jobs.filter((j) => j.state === "done").length;
  useEffect(() => {
    if (finishedCount) refresh();
  }, [finishedCount, refresh]);

  async function importFiles(files: File[]) {
    if (!files.length) return;
    setUploads(files.map((f) => ({ name: f.name, progress: 0 })));
    const imported: { slug: string; title: string }[] = [];
    for (let i = 0; i < files.length; i++) {
      try {
        const song = await api.importFile(files[i], (p) =>
          setUploads((u) => u.map((x, k) => (k === i ? { ...x, progress: p } : x))),
        );
        imported.push({ slug: song.slug, title: song.title });
        setUploads((u) => u.map((x, k) => (k === i ? { ...x, progress: 1 } : x)));
      } catch (e) {
        setUploads((u) => u.map((x, k) => (k === i ? { ...x, error: String((e as Error).message) } : x)));
      }
    }
    refresh();
    setUploads((u) => u.filter((x) => x.error)); // keep only the ones that failed on screen
    if (imported.length) setSeparating(imported);
  }

  async function remove(song: Song) {
    if (!confirm(`Remove "${song.title}" from the library?\n\nIts folder is moved to data/trash, not deleted.`)) return;
    try {
      await api.removeSong(song.slug);
      refresh();
    } catch (e) {
      alert(String((e as Error).message));
    }
  }

  const running = jobs.filter((j) => j.state === "running" || j.state === "queued");
  const recentFailures = jobs.filter((j) => j.state === "failed").slice(-3);
  const autoDevice = info?.devices.find((d) => d.id === (info.device_setting && info.device_setting !== "auto" ? info.device_setting : info.auto_device));

  return (
    <div
      className="page library"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void importFiles(Array.from(e.dataTransfer.files));
      }}
    >
      <header className="topbar">
        <h1>
          CBL <span>Stems</span>
        </h1>
        <div className="spacer" />
        {autoDevice && <span className="chip">{autoDevice.name}</span>}
        <a className="button small" href="#/models" title="Download, add and choose separation models">
          Models
        </a>
        {info?.packaged && (
          <button className="small" onClick={() => quitApp()} title="Stop CBL Stems (closing its window does too)">
            Quit
          </button>
        )}
        {info && <VersionButton version={info.version} status={updates.status} setStatus={updates.setStatus} />}
      </header>
      <UpdateBanner status={updates.status} setStatus={updates.setStatus} jobs={jobs} />

      <section className="dropzone" onClick={() => fileInput.current?.click()}>
        <strong>Drop songs here</strong> or click to choose files
        <div className="muted small-text">WAV, FLAC, MP3, M4A, or a video file (its audio is used)</div>
        <input
          ref={fileInput}
          type="file"
          multiple
          accept={ACCEPT}
          hidden
          onChange={(e) => {
            void importFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
      </section>

      {uploads.map((u, i) => (
        <div key={i} className={`job ${u.error ? "job-failed" : ""}`}>
          <div className="job-line">
            <strong>{u.name}</strong>
            <span>{u.error ? "Import failed" : `Importing ${Math.round(u.progress * 100)}%`}</span>
            {u.error && (
              <button className="small" onClick={() => setUploads((x) => x.filter((_, k) => k !== i))}>
                Dismiss
              </button>
            )}
          </div>
          {u.error ? <div className="error-text">{u.error}</div> : <div className="progress"><div style={{ width: `${u.progress * 100}%` }} /></div>}
        </div>
      ))}

      {(running.length > 0 || recentFailures.length > 0) && (
        <section className="jobs">
          <h2>Jobs</h2>
          {[...running, ...recentFailures].map((j) => (
            <JobProgress key={j.id} job={j} />
          ))}
        </section>
      )}

      {error && <div className="banner error">{error}</div>}
      {songs && songs.length === 0 && <p className="empty">The library is empty. Import a song to start.</p>}
      {songs && songs.length > 0 && (
        <div className="search-row">
          <input
            type="search"
            className="search"
            placeholder="Search titles and lyrics…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setQuery("")}
          />
          {hits && (
            <span className="muted small-text">
              {hits.size} of {songs.length} songs
            </span>
          )}
        </div>
      )}
      {songs && songs.length > 0 && hits?.size === 0 && <p className="empty">No song has “{query.trim()}” in its title or lyrics.</p>}
      {songs && songs.length > 0 && hits?.size !== 0 && (
        <table className="songs">
          <thead>
            <tr>
              <th>Song</th>
              <th>Length</th>
              <th>BPM</th>
              <th title="The key it was found in; → the key you last played it in">Key</th>
              <th>Stems</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {songs.filter((s) => !hits || hits.has(s.slug)).map((s) => {
              const job = activeJob(jobs, s.slug);
              const run = s.runs.find((r) => r.name === s.run);
              let status: ReactNode = <span className="muted">Not separated yet</span>;
              if (run) status = <span>{run.stems.length} stems{run.excerpt ? " (excerpt)" : ""}</span>;
              const verb = job ? { analyse: "Analysing", chords: "Finding chords", pitch: "Preparing high-quality key", lyrics: "Finding lyrics", notes: "Finding notes", separate: "Separating", split: "Splitting", download: "Downloading", add_model: "Adding" }[job.kind] : "";
              if (job?.state === "queued") status = <span className="accent">{job.kind === "separate" ? (job.message.startsWith("Waiting for the model") ? "Waiting for the model to download" : "Queued") : `${verb}: queued`}</span>;
              if (job?.state === "running")
                status = (
                  <span className="accent">
                    {job.progress > 0 ? `${verb} ${Math.round(job.progress * 100)}%` : job.message}
                  </span>
                );
              const a = s.analysis;
              const hit = hits?.get(s.slug);
              return (
                <tr key={s.slug}>
                  <td className="title-cell">
                    {renaming?.slug === s.slug ? (
                      <input
                        type="text"
                        className="rename"
                        value={renaming.title}
                        autoFocus
                        onChange={(e) => setRenaming({ slug: s.slug, title: e.target.value })}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void saveTitle();
                          if (e.key === "Escape") setRenaming(null);
                        }}
                        onBlur={() => void saveTitle()}
                      />
                    ) : (
                      <>
                        {run ? <a href={`#/song/${encodeURIComponent(s.slug)}`}>{s.title}</a> : s.title}
                        <button
                          className="icon-btn rename-btn"
                          title="Rename"
                          aria-label={`Rename ${s.title}`}
                          onClick={() => setRenaming({ slug: s.slug, title: s.title })}
                        >
                          ✎
                        </button>
                      </>
                    )}
                    {hit?.line && <div className="hit-line">“{hit.line}”</div>}
                  </td>
                  <td className="muted">{formatDuration(s.duration)}</td>
                  <td>
                    {a?.bpm ? Math.round(a.bpm) : ""}
                    {a?.bpm && s.speed !== 1 ? (
                      <span className="accent" title={`Last played at ${Math.round(s.speed * 100)}%`}>
                        {" "}
                        → {Math.round(a.bpm * s.speed)}
                      </span>
                    ) : null}
                  </td>
                  <td>
                    {a?.key ?? ""}
                    {a?.key && s.transpose !== 0 ? (
                      <span className="accent" title={`Last played ${semitoneLabel(s.transpose)} semitones`}>
                        {" "}
                        → {transposeKey(a.key, s.transpose)}
                      </span>
                    ) : null}
                  </td>
                  <td>{status}</td>
                  <td className="actions">
                    {run && (
                      <a className="button small primary" href={`#/song/${encodeURIComponent(s.slug)}`}>
                        Open
                      </a>
                    )}
                    {run && !a && (
                      <button className="small" disabled={!!job} onClick={() => api.analyse([s.slug])} title="Find BPM, key and chords">
                        Analyse
                      </button>
                    )}
                    <button className="small" disabled={!!job} onClick={() => setSeparating([{ slug: s.slug, title: s.title }])}>
                      {run ? "Separate again…" : "Separate…"}
                    </button>
                    <button className="small ghost" disabled={!!job} onClick={() => remove(s)} title="Move to data/trash">
                      Remove
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {info && <p className="footer muted small-text">Library folder: {info.library}</p>}

      {dragging && <div className="drop-overlay">Drop to import</div>}
      {separating && (
        <SeparateDialog songs={separating} info={info} jobs={jobs} onClose={() => { setSeparating(null); refresh(); }} />
      )}
    </div>
  );
}
