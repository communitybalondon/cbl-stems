import Header from "./Header";
import { useState, type CSSProperties } from "react";
import { api, stemColour, type EngineInfo, type Job } from "./api";
import { quitApp } from "./lifecycle";
import { JobProgress } from "./SeparateDialog";

const live = (j: Job) => j.state === "queued" || j.state === "running";

/** The songs folder, with Change (packaged app only; used after a restart). */
export function SongsFolder({ info, onSaved }: { info: EngineInfo; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const [path, setPath] = useState(info.settings.library || info.data_folder);
  const [error, setError] = useState("");
  const chosen = info.settings.library || info.data_folder;
  const pending = chosen !== info.data_folder; // saved, but the app still uses the old one until it restarts

  async function save() {
    setError("");
    try {
      await api.saveSettings({ library: path });
      setEditing(false);
      onSaved();
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  return (
    <div className="songs-folder">
      {editing ? (
        <div className="row">
          <input type="text" value={path} onChange={(e) => setPath(e.target.value)} autoFocus />
          <button className="small primary" onClick={save} disabled={!path.trim()}>
            Save
          </button>
          <button className="small" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </div>
      ) : (
        <div className="row">
          <code className="path">{info.data_folder}</code>
          <button className="small" onClick={() => setEditing(true)}>
            Change…
          </button>
        </div>
      )}
      {error && <p className="error-text">{error}</p>}
      {pending && (
        <p className="warning">
          The new folder (<code>{chosen}</code>) is used after a restart. Songs already in the old folder stay there: move
          them across yourself if you want them in the new one.{" "}
          <button className="small primary" onClick={() => quitApp(true)}>
            Restart now
          </button>
        </p>
      )}
    </div>
  );
}

const PICKS = [
  { id: "bs-roformer-sw", why: "The best quality: the one to use for real work. About 2 minutes for a 4-minute song on an M-series Mac or an NVIDIA card; much longer on a computer without either." },
  { id: "htdemucs-6s", why: "Much smaller and faster, lower quality. Good if the computer is slow or space is short." },
];

/** First start of the packaged app: songs folder, a model, how to use it. */
export default function Welcome({ info, jobs, onInfoChanged }: { info: EngineInfo; jobs: Job[]; onInfoChanged: () => void }) {
  const [error, setError] = useState("");
  const anyModel = info.models.some((m) => m.installed);

  async function download(id: string) {
    setError("");
    try {
      await api.downloadModel(id);
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  async function start() {
    await api.saveSettings({ welcome_done: true });
    onInfoChanged();
    window.location.hash = "#/";
  }

  return (
    <>
      <Header info={info} title="CBL Stems" library={false} models={false} />
      <div className="page-body welcome">
      <h1>Welcome to CBL Stems</h1>
      <p className="muted">
        It splits songs into vocals, bass, drums, guitar, piano and other on this computer, so you can learn parts, loop and
        slow down sections, see the chords and notes, and make a cifra. Three quick things first.
      </p>

      <section className="welcome-step">
        <h2>1. Where your songs are kept</h2>
        <SongsFolder info={info} onSaved={onInfoChanged} />
        <p className="hint">Each song gets a folder here with its stems, analysis and exports. Separated stems take about 100 MB per song.</p>
      </section>

      <section className="welcome-step">
        <h2>2. Download a separation model</h2>
        <p className="hint">The model is what does the separating. You can add others later on the Models screen.</p>
        {PICKS.map((p) => {
          const m = info.models.find((x) => x.id === p.id);
          if (!m) return null;
          const job = jobs.find((j) => j.kind === "download" && j.model_id === m.id && live(j));
          const failed = [...jobs].reverse().find((j) => j.kind === "download" && j.model_id === m.id && !live(j) && j.state === "failed");
          return (
            <div key={m.id} className="model-card compact">
              <div className="model-head">
                <h3>{m.name}</h3>
                {m.installed && <span className="badge ok">Downloaded</span>}
                <div className="spacer" />
                {!m.installed && !job && (
                  <button className="small primary" onClick={() => download(m.id)}>
                    Download{m.size_mb ? ` (~${m.size_mb} MB)` : ""}
                  </button>
                )}
              </div>
              <div className="stem-checks">
                {m.stems.map((s) => (
                  <span key={s} className="check static" style={{ "--c": stemColour(s) } as CSSProperties}>
                    {s}
                  </span>
                ))}
              </div>
              <p className="small-text model-notes">{p.why}</p>
              {job && <JobProgress job={job} showTitle={false} />}
              {!job && failed && !m.installed && <div className="error-text">Download failed: {failed.error}</div>}
            </div>
          );
        })}
        {error && <p className="error-text">{error}</p>}
      </section>

      <section className="welcome-step">
        <h2>3. How it works</h2>
        <ul className="how">
          <li>
            <strong>Drop a song</strong> (MP3, WAV, M4A, FLAC, or a video) onto the library page. Choose the model and press
            Separate; the beats, key and chords are found right after.
          </li>
          <li>
            <strong>Open the song</strong> to play the stems: mute, solo and turn them up or down; drag on the ruler to loop a
            section; slow it down or change the key.
          </li>
          <li>
            Under the lanes: the <strong>cifra</strong> (lyrics with chords, as PDF) and the <strong>piano roll</strong> (the notes
            each instrument plays, also as MIDI).
          </li>
          <li>
            <strong>To stop CBL Stems</strong>, close its window (or press <em>Quit</em> at the top of the library). If a
            separation is still running, it finishes first. To open it again, open the app.
          </li>
        </ul>
      </section>

      <div className="buttons left">
        <button className="primary" onClick={start}>
          {anyModel ? "Start" : "Start (download a model first)"}
        </button>
      </div>
      </div>
    </>
  );
}
