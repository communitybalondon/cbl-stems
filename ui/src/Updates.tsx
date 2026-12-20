import { useCallback, useEffect, useState } from "react";
import { api, type Job, type UpdateStatus } from "./api";
import { quitApp } from "./lifecycle";

// The packaged app's updates: a banner in the Library and the version number as a
// "check now" button. The engine checks by itself (at the start, then every few hours).

export function useUpdates(packaged: boolean) {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const refresh = useCallback(() => {
    api.updateStatus().then(setStatus, () => {});
  }, []);
  // Every second while something's happening (or the first check after the start is still to come).
  const busy =
    status?.checking || status?.download.state === "downloading" || (status?.enabled && status.checked_at === null);
  useEffect(() => {
    if (!packaged) return;
    refresh();
    const t = window.setInterval(refresh, busy ? 1000 : 60_000);
    return () => window.clearInterval(t);
  }, [packaged, busy, refresh]);
  return { status, setStatus, refresh };
}

/** "- a line\n  more of it\n- next" -> ["a line more of it", "next"] */
function noteLines(notes: string): string[] {
  const out: string[] = [];
  for (const raw of notes.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    if (line.startsWith("- ") || !out.length) out.push(line.replace(/^- /, ""));
    else out[out.length - 1] += " " + line;
  }
  return out;
}

export function UpdateBanner({
  status,
  setStatus,
  jobs,
}: {
  status: UpdateStatus | null;
  setStatus: (s: UpdateStatus) => void;
  jobs: Job[];
}) {
  const [showNotes, setShowNotes] = useState(false);
  const [hidden, setHidden] = useState("");
  const [error, setError] = useState("");
  if (!status || !status.enabled) return null;
  const busyJob = jobs.find((j) => j.state === "queued" || j.state === "running");

  const act = (f: () => Promise<UpdateStatus>) => {
    setError("");
    f().then(setStatus, (e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  };

  if (status.failed && hidden !== `failed-${status.failed.version}`) {
    return (
      <div className="banner error update-banner">
        <div>
          The update to {status.failed.version} didn't install, so CBL Stems is still on {status.current}.
          {status.failed.error && <div className="small-text update-error">{status.failed.error}</div>}
        </div>
        <div className="update-actions">
          <button
            className="small primary"
            disabled={!!busyJob}
            title={busyJob ? "Wait for the current job to finish" : "Restart CBL Stems and try installing it again"}
            onClick={() => act(async () => {
              const s = await api.forgetFailedUpdate();
              void quitApp(true);
              return s;
            })}
          >
            Try again
          </button>
          <button className="small" onClick={() => setHidden(`failed-${status.failed!.version}`)}>
            Not now
          </button>
        </div>
      </div>
    );
  }

  if (status.just_updated && !(status.available && status.latest)) {
    const done = noteLines(status.just_updated.notes);
    return (
      <div className="banner update-banner updated">
        <div>
          CBL Stems was updated to {status.just_updated.version}.
          {done.length > 0 && (
            <ul className="update-notes">
              {done.map((l, i) => (
                <li key={i}>{l}</li>
              ))}
            </ul>
          )}
        </div>
        <div className="update-actions">
          <button className="small primary" onClick={() => act(api.updateSeen)}>
            OK
          </button>
        </div>
      </div>
    );
  }

  if (!status.available || !status.latest || hidden === status.latest) return null;
  if (status.failed?.version === status.latest) return null; // "Not now" on a failed one: until Try again
  const d = status.download;
  const lines = noteLines(status.notes);
  const pct = d.total ? Math.min(100, Math.round((d.done / d.total) * 100)) : 0;

  let message: React.ReactNode;
  let actions: React.ReactNode = null;
  if (status.needs_installer) {
    message = <>CBL Stems {status.latest} is available. This one needs the new installer.</>;
    actions = (
      <a className="button small primary" href={status.installer_url} target="_blank" rel="noreferrer">
        Download the installer
      </a>
    );
  } else if (d.state === "downloading") {
    message = <>Downloading CBL Stems {status.latest}… {pct}%</>;
  } else if (d.state === "ready") {
    message = (
      <>
        CBL Stems {status.latest} is downloaded. Restart to install it (a minute or two; your songs stay as they are).
      </>
    );
    actions = (
      <button
        className="small primary"
        disabled={!!busyJob}
        title={busyJob ? "Wait for the current job to finish" : "Restart CBL Stems and install the update"}
        onClick={() => void quitApp(true)}
      >
        {busyJob ? "Restart after the job" : "Restart now"}
      </button>
    );
  } else {
    message = (
      <>
        CBL Stems {status.latest} is available (you have {status.current}).
        {d.state === "failed" && <div className="small-text update-error">Couldn't download it: {d.error}</div>}
      </>
    );
    actions = (
      <button className="small primary" onClick={() => act(api.installUpdate)}>
        {d.state === "failed" ? "Try again" : "Update"}
      </button>
    );
  }

  return (
    <div className="banner update-banner">
      <div>
        {message}
        {error && <div className="small-text update-error">{error}</div>}
        {showNotes && lines.length > 0 && (
          <ul className="update-notes">
            {lines.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="update-actions">
        {lines.length > 0 && (
          <button className="small" onClick={() => setShowNotes(!showNotes)}>
            {showNotes ? "Hide what's new" : "What's new"}
          </button>
        )}
        {actions}
        {d.state !== "downloading" && (
          <button className="small" title="Hide this until the app is opened again" onClick={() => setHidden(status.latest!)}>
            Later
          </button>
        )}
      </div>
    </div>
  );
}

/** The version number; in the packaged app it checks for updates when clicked. */
export function VersionButton({
  version,
  status,
  setStatus,
}: {
  version: string;
  status: UpdateStatus | null;
  setStatus: (s: UpdateStatus) => void;
}) {
  const [note, setNote] = useState("");
  if (!status) return <span className="muted small-text">v{version}</span>;
  if (!status.enabled) {
    return (
      <span className="muted small-text" title={status.why_not}>
        v{version}
      </span>
    );
  }
  const check = async () => {
    setNote("Checking…");
    try {
      const s = await api.checkForUpdate();
      setStatus(s);
      setNote(s.error ? "Couldn't check" : s.available ? `${s.latest} is available` : "Up to date");
      if (s.error) setNote(`Couldn't check: ${s.error}`);
    } catch (e) {
      setNote(`Couldn't check: ${e instanceof Error ? e.message : String(e)}`);
    }
    window.setTimeout(() => setNote(""), 6000);
  };
  const checked = status.checked_at ? new Date(status.checked_at * 1000).toLocaleString() : "not yet";
  return (
    <button className="link-button muted small-text" onClick={check} title={`Check for updates (last checked: ${checked})`}>
      {note || `v${version}`}
    </button>
  );
}
