import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import {
  api,
  stemColour,
  type Architecture,
  type EngineInfo,
  type Job,
  type ModelList,
  type GatedEngines,
  type ModelStatus,
  type UploadedFile,
  type VerifyResult,
} from "./api";
import { JobProgress } from "./SeparateDialog";
import { SongsFolder } from "./Welcome";
import { quitApp } from "./lifecycle";

type Props = { info: EngineInfo | null; jobs: Job[]; onInfoChanged: () => void };

const live = (j: Job) => j.state === "queued" || j.state === "running";

// The Models screen: what's downloaded, download / check / delete, the default, your own models, settings.
export default function Models({ info, jobs, onInfoChanged }: Props) {
  const [list, setList] = useState<ModelList | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [checks, setChecks] = useState<Record<string, VerifyResult | "checking">>({});
  const [device, setDevice] = useState(info?.device_setting ?? "auto");

  const load = useCallback(() => {
    api
      .models()
      .then(setList)
      .catch((e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(load, [load]);
  useEffect(() => setDevice(info?.device_setting ?? "auto"), [info?.device_setting]);

  // A download or "add model" job finished: refresh the list (and the engine info other screens use).
  const finishedModelJobs = jobs.filter((j) => (j.kind === "download" || j.kind === "add_model") && !live(j)).length;
  useEffect(() => {
    if (finishedModelJobs) {
      load();
      onInfoChanged();
    }
  }, [finishedModelJobs, load, onInfoChanged]);

  async function act(f: () => Promise<unknown>) {
    setError("");
    try {
      await f();
    } catch (e) {
      setError(String((e as Error).message));
    }
    load();
    onInfoChanged();
  }

  async function check(m: ModelStatus) {
    setChecks((c) => ({ ...c, [m.id]: "checking" }));
    try {
      const res = await api.verifyModel(m.id);
      setChecks((c) => ({ ...c, [m.id]: res }));
    } catch (e) {
      setError(String((e as Error).message));
      setChecks((c) => {
        const { [m.id]: _drop, ...rest } = c;
        return rest;
      });
    }
  }

  function remove(m: ModelStatus) {
    const what = m.builtin
      ? `Delete the files of ${m.name} (${Math.round(m.disk_mb)} MB)? It stays in the list, so you can download it again.`
      : `Delete ${m.name} (${Math.round(m.disk_mb)} MB)? It's one of your own models, so it also leaves the list.`;
    if (!window.confirm(`${what}\n\nSongs already separated with it keep their stems.`)) return;
    void act(() => api.deleteModel(m.id));
  }

  const autoName = info?.devices.find((d) => d.id === info.auto_device)?.name ?? "";

  return (
    <div className="page models">
      <header className="topbar">
        <a className="button back" href="#/" title="Back to the library">
          ‹ Library
        </a>
        <h1>Models</h1>
        <div className="spacer" />
        <button className="primary" onClick={() => setAdding(true)}>
          Add a model…
        </button>
        {info?.packaged && (
          <button onClick={() => quitApp()} title="Stop CBL Stems (closing its window does too)">
            Quit
          </button>
        )}
      </header>

      {error && <div className="banner error">{error}</div>}

      <section className="settings-box">
        <label className="field">
          <span>Separate on</span>
          <select
            value={device}
            onChange={(e) => {
              setDevice(e.target.value);
              void act(() => api.saveSettings({ device: e.target.value }));
            }}
          >
            <option value="auto">Automatic ({autoName})</option>
            {info?.devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <p className="hint">
          The default for new separations (you can still change it in the Separate dialog). Models are kept in{" "}
          <code>{list?.models_folder ?? "…"}</code>.
        </p>
        {info?.packaged && (
          <div className="field">
            <span>Songs folder</span>
            <SongsFolder info={info} onSaved={onInfoChanged} />
          </div>
        )}
        {info?.packaged && (
          <label className="check-line">
            <input
              type="checkbox"
              checked={info.settings.app_window}
              onChange={(e) => void act(() => api.saveSettings({ app_window: e.target.checked }))}
            />
            Open in its own window (uses Chrome or Edge if installed; otherwise a browser tab). Used from the next start.
          </label>
        )}
      </section>

      {!list && !error && <p className="muted">Reading the models…</p>}
      <div className="model-list">
        {list?.models.map((m) => {
          const job = jobs.find((j) => j.kind === "download" && j.model_id === m.id && live(j));
          const lastFailed = [...jobs].reverse().find((j) => j.kind === "download" && j.model_id === m.id && !live(j));
          const c = checks[m.id];
          return (
            <section key={m.id} className={`model-card ${m.installed ? "installed" : ""}`}>
              <div className="model-head">
                <h2>{m.name}</h2>
                {m.default && <span className="badge accent">Default</span>}
                {m.source === "local" && <span className="badge">Your model</span>}
                <span className={`badge ${m.installed ? "ok" : ""}`}>{m.installed ? "Downloaded" : "Not downloaded"}</span>
                <div className="spacer" />
                {m.installed && !m.default && (
                  <button className="small" onClick={() => act(() => api.setDefaultModel(m.id))}>
                    Make default
                  </button>
                )}
                {m.installed && (
                  <button className="small" disabled={c === "checking"} onClick={() => check(m)} title="Re-read the files and compare them with their checksums">
                    {c === "checking" ? "Checking…" : "Check files"}
                  </button>
                )}
                {!m.installed && m.can_download && !job && (
                  <button className="small primary" onClick={() => act(() => api.downloadModel(m.id))}>
                    {m.partial_mb > 0 ? `Carry on downloading (${Math.round(m.partial_mb)} MB done)` : `Download${m.size_mb ? ` (~${m.size_mb} MB)` : ""}`}
                  </button>
                )}
                {(m.installed || m.partial_mb > 0) && !job && (
                  <button className="small ghost danger" onClick={() => remove(m)}>
                    Delete…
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
              <div className="muted small-text model-meta">
                Type: {m.architecture}
                {m.installed ? ` · ${Math.round(m.disk_mb)} MB on disk` : m.size_mb ? ` · about ${m.size_mb} MB` : ""}
                {m.license && ` · Licence: ${m.license}`}
                {m.trusted_pickle && " · loaded in trusted mode (official files)"}
              </div>
              {m.notes && <p className="small-text model-notes">{m.notes}</p>}
              {job && <JobProgress job={job} showTitle={false} />}
              {!job && lastFailed?.state === "failed" && !m.installed && (
                <div className="error-text">Download failed: {lastFailed.error}</div>
              )}
              {c && c !== "checking" && (
                <div className={c.ok ? "ok-text small-text" : "error-text"}>
                  {c.ok
                    ? "Files OK: they match their checksums."
                    : c.files
                        .filter((f) => !f.ok)
                        .map((f) => `${f.file}: ${f.missing ? "missing" : "doesn't match (damaged or replaced)"}`)
                        .join(" · ") + ". Delete the model and download (or add) it again."}
                </div>
              )}
            </section>
          );
        })}
      </div>

      <NoteEngines />

      <p className="hint">
        New models come out often (most as a <code>.ckpt</code> + <code>.yaml</code> pair on Hugging Face). Add one with{" "}
        <em>Add a model…</em>: from files you downloaded, or by pasting the two links. Any model type the separation code
        supports works; it's test-loaded before it's saved.
      </p>

      {adding && list && <AddModelDialog architectures={list.architectures} jobs={jobs} onClose={() => setAdding(false)} />}
    </div>
  );
}

// --- Add a model ----------------------------------------------------------------------------
type AddProps = { architectures: Architecture[]; jobs: Job[]; onClose: () => void };

function AddModelDialog({ architectures, jobs, onClose }: AddProps) {
  const [mode, setMode] = useState<"files" | "links">("files");
  const [token, setToken] = useState<string | null>(null);
  const [config, setConfig] = useState<UploadedFile | null>(null);
  const [checkpoint, setCheckpoint] = useState<UploadedFile | null>(null);
  const [uploading, setUploading] = useState<{ name: string; frac: number } | null>(null);
  const [configUrl, setConfigUrl] = useState("");
  const [checkpointUrl, setCheckpointUrl] = useState("");
  const [reading, setReading] = useState(false);
  const [name, setName] = useState("");
  const [arch, setArch] = useState("");
  const [license, setLicense] = useState("");
  const [notes, setNotes] = useState("");
  const [trusted, setTrusted] = useState(false);
  const [error, setError] = useState("");
  const [jobId, setJobId] = useState<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const tokenRef = useRef<string | null>(null);
  tokenRef.current = token;

  const job = jobs.find((j) => j.id === jobId);
  const finished = !!job && !live(job);

  function gotConfig(c: UploadedFile) {
    setConfig(c);
    setToken(c.token);
    if (c.architecture) setArch(c.architecture);
    setName((n) => n || niceName(c.file));
  }

  async function uploadFiles(files: File[]) {
    setError("");
    let tok = tokenRef.current;
    // the config first, so its stems and type show while the big file uploads
    const ordered = [...files].sort((a, b) => Number(!/\.ya?ml$/i.test(a.name)) - Number(!/\.ya?ml$/i.test(b.name)));
    for (const f of ordered) {
      setUploading({ name: f.name, frac: 0 });
      try {
        const res = await api.uploadModelFile(f, tok, (frac) => setUploading({ name: f.name, frac }));
        tok = res.token;
        setToken(tok);
        if (res.kind === "config") gotConfig(res);
        else {
          setCheckpoint(res);
          setName((n) => n || niceName(res.file));
        }
      } catch (e) {
        setError(String((e as Error).message));
      }
    }
    setUploading(null);
  }

  async function readConfigLink() {
    setError("");
    setReading(true);
    try {
      gotConfig(await api.configFromLink(configUrl, token));
    } catch (e) {
      setError(String((e as Error).message));
    }
    setReading(false);
  }

  async function add() {
    if (!config || !token) return;
    setError("");
    try {
      const res = await api.addModel({
        token,
        name: name.trim(),
        architecture: arch,
        config: { file: config.file, url: config.url ?? null },
        checkpoint: mode === "links" ? { url: checkpointUrl.trim() } : { file: checkpoint?.file ?? null },
        trusted_pickle: trusted,
        license,
        notes,
      });
      setJobId(res.job);
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  function close() {
    // files uploaded but never added: tidy them away
    if (token && jobId === null) void api.discardUpload(token).catch(() => {});
    onClose();
  }

  const archInfo = architectures.find((a) => a.id === arch);
  const haveWeights = mode === "links" ? /^https?:\/\//.test(checkpointUrl.trim()) : !!checkpoint;
  const ready = !!config && haveWeights && !!name.trim() && !!arch && !archInfo?.missing_package && !uploading;
  const common = useMemo(() => architectures.filter((a) => a.common), [architectures]);
  const others = useMemo(() => architectures.filter((a) => !a.common), [architectures]);
  const label = (a: Architecture) =>
    `${a.id}${a.missing_package ? ` (needs the ${a.missing_package} package)` : a.tested ? "" : " (not tested with CBL Stems yet)"}`;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !uploading && close()}>
      <div className="modal wide" role="dialog" aria-label="Add a model">
        <h2>Add a model</h2>

        {jobId !== null ? (
          <>
            {job && <JobProgress job={job} showTitle={false} />}
            {job?.state === "done" && (
              <p className="ok-text">
                Added. It's in the list, and in the Separate dialog's model choice. Try it on a song you know well.
              </p>
            )}
            {job?.state === "failed" && (
              <p className="muted small-text">
                Nothing was saved. Usually the model type doesn't match the files, or the .yaml belongs to a different model
                file. Check the model's page and try again.
              </p>
            )}
            <div className="buttons">
              <button onClick={onClose}>{finished ? "Close" : "Close (keeps going)"}</button>
              {job?.state === "failed" && (
                <button className="primary" onClick={() => { setJobId(null); setConfig(null); setCheckpoint(null); setToken(null); }}>
                  Try again
                </button>
              )}
            </div>
          </>
        ) : (
          <>
            <p className="hint">
              A model is two files: its weights (<code>.ckpt</code>, <code>.pth</code>, <code>.th</code>…) and its config (
              <code>.yaml</code>). They're usually on the model's Hugging Face page.
            </p>
            <div className="seg">
              <button className={mode === "files" ? "on" : ""} onClick={() => setMode("files")}>
                Files on this computer
              </button>
              <button className={mode === "links" ? "on" : ""} onClick={() => setMode("links")}>
                Download links
              </button>
            </div>

            {mode === "files" ? (
              <div
                className="dropzone small"
                onClick={() => fileInput.current?.click()}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  void uploadFiles(Array.from(e.dataTransfer.files));
                }}
              >
                <div className="drop-title">
                  <strong>Drop the .yaml and the model file here</strong> or click to choose
                </div>
                <input
                  ref={fileInput}
                  type="file"
                  multiple
                  hidden
                  accept=".yaml,.yml,.ckpt,.pth,.pt,.th,.bin,.safetensors"
                  onChange={(e) => {
                    void uploadFiles(Array.from(e.target.files ?? []));
                    e.target.value = "";
                  }}
                />
                <div className="file-lines">
                  <div>Config: {config ? <strong>{config.file}</strong> : <span className="muted">—</span>}</div>
                  <div>
                    Model file:{" "}
                    {checkpoint ? (
                      <strong>
                        {checkpoint.file} ({Math.round(checkpoint.size_mb ?? 0)} MB)
                      </strong>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </div>
                  {uploading && (
                    <div>
                      Copying {uploading.name}… {Math.round(uploading.frac * 100)}%
                      <div className="progress">
                        <div style={{ width: `${uploading.frac * 100}%` }} />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <>
                <label className="field">
                  <span>Config link</span>
                  <div className="row">
                    <input
                      type="text"
                      value={configUrl}
                      placeholder="https://huggingface.co/…/config.yaml"
                      onChange={(e) => setConfigUrl(e.target.value)}
                    />
                    <button className="small" disabled={!configUrl.trim() || reading} onClick={readConfigLink}>
                      {reading ? "Reading…" : "Read"}
                    </button>
                  </div>
                </label>
                <label className="field">
                  <span>Model file link</span>
                  <input
                    type="text"
                    value={checkpointUrl}
                    placeholder="https://huggingface.co/…/model.ckpt"
                    onChange={(e) => setCheckpointUrl(e.target.value)}
                  />
                </label>
                <p className="hint">The model file downloads when you press Add (it can take a few minutes). Page links work too.</p>
              </>
            )}

            {config && (
              <>
                <div className="field">
                  <span>Stems</span>
                  <div className="stem-checks">
                    {(config.stems ?? []).map((s) => (
                      <span key={s} className="check static" style={{ "--c": stemColour(s) } as CSSProperties}>
                        {s}
                      </span>
                    ))}
                  </div>
                </div>
                <label className="field">
                  <span>Model type</span>
                  <div>
                    <select value={arch} onChange={(e) => setArch(e.target.value)}>
                      {!arch && <option value="">Choose…</option>}
                      <optgroup label="Common">
                        {common.map((a) => (
                          <option key={a.id} value={a.id} disabled={!!a.missing_package}>
                            {label(a)}
                          </option>
                        ))}
                      </optgroup>
                      <optgroup label="Other types">
                        {others.map((a) => (
                          <option key={a.id} value={a.id} disabled={!!a.missing_package}>
                            {label(a)}
                          </option>
                        ))}
                      </optgroup>
                    </select>
                    <div className="hint">
                      {config.architecture
                        ? `Guessed from the config. Change it if the model's page says otherwise.`
                        : "Couldn't tell from the config: pick the type the model's page names."}
                    </div>
                  </div>
                </label>
              </>
            )}

            <label className="field">
              <span>Name</span>
              <input type="text" value={name} placeholder="e.g. Mel-RoFormer vocals (becruily)" onChange={(e) => setName(e.target.value)} />
            </label>
            <label className="field">
              <span>Licence</span>
              <input type="text" value={license} placeholder="from the model's page, e.g. MIT, CC BY-NC" onChange={(e) => setLicense(e.target.value)} />
            </label>
            <label className="field">
              <span>Notes</span>
              <input type="text" value={notes} placeholder="where it's from, what it's good at" onChange={(e) => setNotes(e.target.value)} />
            </label>
            <details className="advanced">
              <summary>Advanced</summary>
              <label className="check-line">
                <input type="checkbox" checked={trusted} onChange={(e) => setTrusted(e.target.checked)} />
                Load in trusted mode
              </label>
              <p className="hint">
                Only for official files that won't load otherwise (the app says so). Trusted mode can run code hidden in the
                file, so never tick it for files from somewhere you don't trust.
              </p>
            </details>

            {error && <p className="error-text">{error}</p>}
            <div className="buttons">
              <button onClick={close} disabled={!!uploading}>
                Cancel
              </button>
              <button className="primary" disabled={!ready} onClick={add}>
                Add model
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function niceName(file: string): string {
  return file
    .replace(/\.[^.]+$/, "")
    .replace(/^config_?/i, "")
    .replace(/[_-]+/g, " ")
    .trim();
}

// --- Note engines: MuScriptor (gated on Hugging Face) ------------------------------------------
function NoteEngines() {
  const [data, setData] = useState<GatedEngines | null>(null);
  const [accepted, setAccepted] = useState(false);
  const [uploading, setUploading] = useState<{ name: string; frac: number } | null>(null);
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const load = useCallback(() => {
    api.noteEngines().then(setData, (e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(load, [load]);
  if (!data) return null;
  const missing = data.engines.filter((e) => !e.ready);
  const needed = !data.engines.some((e) => e.ready); // one size is enough: the others are for comparing
  const medium = data.engines.find((e) => e.id === "muscriptor-medium");

  async function addFile(f: File) {
    setError("");
    setMessage("");
    setUploading({ name: f.name, frac: 0 });
    try {
      const res = await api.addNoteEngineFile(f, (frac) => setUploading({ name: f.name, frac }));
      const name = res.engines.find((e) => e.id === res.added)?.name ?? res.added;
      setMessage(`${name} added: it's checked and ready.`);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(null);
    }
  }

  async function saveToken() {
    setError("");
    setMessage("");
    try {
      const r = await api.saveHfToken(token);
      setToken("");
      const ok = Object.entries(r.access).filter(([, v]) => v).map(([k]) => k);
      setMessage(
        ok.length
          ? `Signed in to Hugging Face as ${r.user}. MuScriptor ${ok.join(" and ")} will download the first time it's used.`
          : `Signed in as ${r.user}, but the conditions aren't accepted yet: open the MuScriptor page(s), accept, then try again.`,
      );
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <section className="settings-box note-engines">
      <h2>Note engines</h2>
      <p className="hint">
        <strong>MuScriptor</strong> finds the notes for piano, guitar, bass and vocals. Its makers ask each person to accept
        its conditions, so it isn't downloaded for you: get it in one of the two ways below. Until then the piano roll uses
        Basic Pitch.
      </p>
      <ul className="engine-status">
        {data.engines.map((e) => (
          <li key={e.id}>
            <strong>{e.name}</strong> ({e.size_mb} MB):{" "}
            {e.ready ? (
              <span className="ok-text">ready{e.from_file ? " (added from a file)" : ""}</span>
            ) : (
              <span className="muted">
                not on this computer (
                <a href={e.page} target="_blank" rel="noreferrer">
                  its page
                </a>
                )
              </span>
            )}
          </li>
        ))}
      </ul>
      {missing.length > 0 && !needed && data.signed_in && (
        <p className="hint">
          To try another size: open its page, accept its conditions there, then pick it in the piano roll's menu. It downloads
          the first time it's used.
        </p>
      )}
      {missing.length > 0 && (
        <details className="get-engine" open={needed}>
          <summary className="small-text">{needed ? "How to get it" : "Other ways to get another size"}</summary>
          <div className="conditions">
            <div className="small-text">MuScriptor's conditions, in short:</div>
            <ul className="small-text">
              {data.conditions.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
            <label className="check-line">
              <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />I accept
              MuScriptor's conditions (full text on its{" "}
              <a href={medium?.page} target="_blank" rel="noreferrer">
                Hugging Face page
              </a>
              ).
            </label>
          </div>
          <div className="engine-way">
            <h3>1. From the church's shared copy</h3>
            <p className="hint">
              Download <code>muscriptor-medium.safetensors</code> from the church's shared Google Drive folder, then add it
              here. It's checked before it's used.
            </p>
            <input
              ref={fileInput}
              type="file"
              accept=".safetensors"
              style={{ display: "none" }}
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) void addFile(f);
              }}
            />
            <button className="primary" disabled={!accepted || !!uploading} onClick={() => fileInput.current?.click()}>
              Add from a file…
            </button>
            {uploading && (
              <span className="muted small-text">
                {" "}
                Adding {uploading.name}… {Math.round(uploading.frac * 100)}%
              </span>
            )}
          </div>
          <div className="engine-way">
            <h3>2. From Hugging Face</h3>
            <ol className="hint">
              <li>
                Make a free account at{" "}
                <a href="https://huggingface.co/join" target="_blank" rel="noreferrer">
                  huggingface.co
                </a>
                .
              </li>
              <li>
                Open the{" "}
                <a href={medium?.page} target="_blank" rel="noreferrer">
                  MuScriptor medium page
                </a>{" "}
                and accept its conditions there.
              </li>
              <li>
                Make an access token (<em>Read</em> is enough) at{" "}
                <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer">
                  huggingface.co/settings/tokens
                </a>{" "}
                and paste it here:
              </li>
            </ol>
            <div className="token-row">
              <input
                type="password"
                placeholder="hf_…"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                autoComplete="off"
              />
              <button disabled={!accepted || !token.trim()} onClick={() => void saveToken()}>
                Sign in
              </button>
              {data.signed_in && <span className="muted small-text">This computer is signed in to Hugging Face already.</span>}
            </div>
          </div>
        </details>
      )}
      {message && <div className="ok-text small-text">{message}</div>}
      {error && <div className="error-text">{error}</div>}
    </section>
  );
}
