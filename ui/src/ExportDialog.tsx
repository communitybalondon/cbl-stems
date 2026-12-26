import { useEffect, useState, type CSSProperties } from "react";
import { api, formatTime, stemColour, type ExportResult, type Job, type Mixer, type Run, type WebCheck } from "./api";
import { semitoneLabel } from "./music";
import { JobProgress } from "./SeparateDialog";
import { fullName, playingTracks } from "./tracks";

type Props = {
  slug: string;
  run: Run;
  mixer: Mixer;
  duration: number;
  loop: { start: number; end: number } | null;
  transpose: number;
  speed: number;
  capo: number;
  metre: string | null;
  jobs: Job[];
  onClose: () => void;
};

// Export the current mix, or stem files, as 24-bit WAV/FLAC (rendered by the engine at full quality).
export default function ExportDialog({ slug, run, mixer, duration, loop, transpose, speed, capo, metre, jobs, onClose }: Props) {
  const changed = transpose !== 0 || speed !== 1;
  const [useChange, setUseChange] = useState(changed);
  const [kind, setKind] = useState<"mix" | "stems">("mix");
  const [format, setFormat] = useState<"wav" | "flac">("wav");
  const tracks = playingTracks(run, mixer); // a split stem's parts in its place
  const [stems, setStems] = useState<Set<string>>(new Set(tracks));
  const [whole, setWhole] = useState(true);
  // With a loop set, the range starts out as the loop (handy for exporting one section).
  const [from, setFrom] = useState(loop ? formatTime(loop.start, true) : "0:00");
  const [to, setTo] = useState(loop ? formatTime(loop.end, true) : formatTime(duration));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ExportResult | null>(null);

  const start = parseTime(from);
  const end = parseTime(to);
  const rangeOk = whole || (start != null && end != null && end > start);

  async function go() {
    setBusy(true);
    setError("");
    try {
      const res = await api.export(slug, {
        run: run.name,
        kind,
        stems: kind === "stems" ? tracks.filter((s) => stems.has(s)) : null,
        mixer,
        format,
        start: whole ? 0 : start,
        end: whole ? null : end,
        semitones: useChange ? transpose : 0,
        speed: useChange ? speed : 1,
      });
      setResult(res);
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  }

  const toggle = (s: string) =>
    setStems((prev) => {
      const next = new Set(prev);
      if (next.has(s)) next.delete(s);
      else next.add(s);
      return next;
    });

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label="Export">
        <h2>Export</h2>
        {!result ? (
          <>
            <div className="field">
              <span>What</span>
              <div className="radios">
                <label>
                  <input type="radio" checked={kind === "mix"} onChange={() => setKind("mix")} /> The mix, as set in the
                  mixer (one stereo file)
                </label>
                <label>
                  <input type="radio" checked={kind === "stems"} onChange={() => setKind("stems")} /> Stem files (one per
                  stem, mixer ignored)
                </label>
              </div>
            </div>
            {kind === "stems" && (
              <div className="field">
                <span>Stems</span>
                <div className="stem-checks">
                  {tracks.map((s) => (
                    <label key={s} className="check" style={{ "--c": stemColour(s) } as CSSProperties}>
                      <input type="checkbox" checked={stems.has(s)} onChange={() => toggle(s)} />
                      {fullName(s)}
                    </label>
                  ))}
                </div>
              </div>
            )}
            <label className="field">
              <span>Format</span>
              <select value={format} onChange={(e) => setFormat(e.target.value as "wav" | "flac")}>
                <option value="wav">WAV, 24-bit</option>
                <option value="flac">FLAC, 24-bit (smaller)</option>
              </select>
            </label>
            <div className="field">
              <span>Range</span>
              <div className="radios">
                <label>
                  <input type="radio" checked={whole} onChange={() => setWhole(true)} /> Whole song
                </label>
                <label className="inline">
                  <input type="radio" checked={!whole} onChange={() => setWhole(false)} /> From
                  <input className="time" value={from} onFocus={() => setWhole(false)} onChange={(e) => setFrom(e.target.value)} />
                  to
                  <input className="time" value={to} onFocus={() => setWhole(false)} onChange={(e) => setTo(e.target.value)} />
                  <span className="muted small-text">(m:ss){loop ? " · starts as the loop" : ""}</span>
                </label>
              </div>
            </div>
            {changed && (
              <div className="field">
                <span>Key / speed</span>
                <label className="radios">
                  <span>
                    <input type="checkbox" checked={useChange} onChange={(e) => setUseChange(e.target.checked)} /> Use the
                    player's settings:{transpose !== 0 && ` key ${semitoneLabel(transpose)}`}
                    {speed !== 1 && ` speed ${Math.round(speed * 100)}%`}
                  </span>
                </label>
              </div>
            )}
            {!rangeOk && <p className="error-text">The range should look like 1:05 to 2:30.</p>}
            {error && <p className="error-text">{error}</p>}
            <div className="buttons">
              <button onClick={onClose}>Close</button>
              <button
                className="primary"
                disabled={busy || !rangeOk || (kind === "stems" && stems.size === 0)}
                onClick={go}
              >
                {busy ? "Exporting…" : "Export"}
              </button>
            </div>
            <WebPackage slug={slug} run={run} mixer={mixer} transpose={transpose} capo={capo} metre={metre} jobs={jobs} />
          </>
        ) : (
          <>
            <p>
              Saved {result.files.length === 1 ? "1 file" : `${result.files.length} files`} in the song's{" "}
              <code>exports</code> folder:
            </p>
            <ul className="files">
              {result.files.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            {result.note && <p className="hint">{result.note}</p>}
            <div className="buttons">
              <button onClick={() => setResult(null)}>Export something else</button>
              <button onClick={() => api.reveal(slug, result.files[0])}>
                {navigator.userAgent.includes("Windows") ? "Show in Explorer" : "Show in Finder"}
              </button>
              <a className="button primary" href={api.exportUrl(slug, result.download)} download={result.download}>
                Download {result.download.endsWith(".zip") ? "zip" : ""}
              </a>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** Advanced: the song as a small folder for the web version (web_export.py). */
function WebPackage({ slug, run, mixer, transpose, capo, metre, jobs }: Pick<Props, "slug" | "run" | "mixer" | "transpose" | "capo" | "metre" | "jobs">) {
  const [open, setOpen] = useState(false);
  const [has, setHas] = useState<WebCheck | null>(null);
  const [keepKey, setKeepKey] = useState(true);
  const [jobId, setJobId] = useState<number | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (open) api.webCheck(slug, run.name, mixer).then(setHas, (e) => setError(String(e.message ?? e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, slug, run.name]);
  const job = jobs.find((j) => j.id === jobId);
  const working = !!job && (job.state === "queued" || job.state === "running");
  const moved = transpose !== 0 || capo !== 0;

  async function go() {
    setError("");
    setJobId(null);
    try {
      const key = keepKey ? { transpose, capo } : { transpose: 0, capo: 0 };
      setJobId((await api.webExport(slug, { run: run.name, mixer, metre, ...key })).job);
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  const spoken = (list: string[]) => list.map(fullName).join(", ");
  return (
    <details className="advanced web-package" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Advanced</summary>
      <h3>Export for web</h3>
      <p className="hint">A small folder of this song for the web version, where the team can play along and practise. The stems become 128 kbps MP3s.</p>
      {has && (
        <ul className="small-text">
          <li>Stems: {spoken(has.tracks)}</li>
          <li>Notes and scores: {has.notes.length ? spoken(has.notes) : "none"}</li>
          {has.no_notes.length > 0 && <li className="warning">No notes found yet for: {spoken(has.no_notes)}. Use Find notes on the Piano roll tab first if you want them on the website.</li>}
          {!has.analysed && <li className="warning">No beats, key or chords found yet.</li>}
          {!has.lyrics && <li className="warning">No lyrics yet, so the Chords tab will be empty. Find them on the Chords tab first if you want them.</li>}
        </ul>
      )}
      {moved && (
        <label className="check-line">
          <input type="checkbox" checked={keepKey} onChange={(e) => setKeepKey(e.target.checked)} />
          Open in the key you have now ({[transpose ? `${semitoneLabel(transpose)} half steps` : "", capo ? `capo ${capo}` : ""].filter(Boolean).join(", ")})
        </label>
      )}
      {error && <p className="error-text">{error}</p>}
      {job?.state === "failed" && <p className="error-text">{job.error}</p>}
      {working && <JobProgress job={job} showTitle={false} />}
      {job?.state === "done" && (
        <div className="web-done">
          <p className="ok-text">Done. It's in the web folder:</p>
          <code>{has?.folder}</code>
          <ul className="small-text">
            <li>
              <strong>The first time,</strong> upload everything inside that folder to the church's website.
            </li>
            <li>
              <strong>After that,</strong> upload only <code>songs/{has?.name}</code> and <code>songs/songs.json</code>.
            </li>
          </ul>
        </div>
      )}
      <div className="buttons left">
        <button className="primary" disabled={working || !has || !!error} onClick={go}>
          {job?.state === "done" ? "Export again" : "Export for web"}
        </button>
        {job?.state === "done" && (
          <>
            <button onClick={() => void api.webReveal().catch((e) => setError(String(e.message ?? e)))}>
              {navigator.userAgent.includes("Windows") ? "Show in Explorer" : "Show in Finder"}
            </button>
            <a className="button" href={`/web-preview/#/song/${encodeURIComponent(has?.name ?? "")}`} target="_blank" rel="noreferrer">
              Try it here
            </a>
          </>
        )}
      </div>
    </details>
  );
}

/** "1:05", "65", "1:05.5" -> seconds. */
function parseTime(text: string): number | null {
  const t = text.trim();
  const m = t.match(/^(\d+):(\d{1,2}(?:\.\d+)?)$/);
  if (m) return Number(m[1]) * 60 + Number(m[2]);
  if (/^\d+(\.\d+)?$/.test(t)) return Number(t);
  return null;
}
