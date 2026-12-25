import { useCallback, useEffect, useState } from "react";
import { api, type EngineInfo } from "./api";
import { onLifecycle, quitApp, type Lifecycle } from "./lifecycle";
import Library from "./Library";
import Models from "./Models";
import SongView from "./SongView";
import { WEB } from "./request";
import { PAGE_ID, useJobs } from "./useJobs";
import { useTheme } from "./theme";
import Welcome from "./Welcome";

// Screens, chosen by the address: #/ is the library, #/song/<slug> is a song, #/models the models.
// The packaged app shows the Welcome page first, until it's been through.
function useRoute(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onChange = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return hash;
}

export default function App() {
  const route = useRoute();
  useTheme(); // light / dark: draw everything again, the stems' colours included
  const { jobs, connected, active } = useJobs();
  const [info, setInfo] = useState<EngineInfo | null>(null);
  const [infoError, setInfoError] = useState("");

  const loadInfo = useCallback(() => {
    api.info().then(setInfo).catch((e) => setInfoError(String(e.message ?? e)));
  }, []);
  useEffect(loadInfo, [loadInfo]);
  const [life, setLife] = useState<Lifecycle>("running");
  useEffect(() => onLifecycle(setLife), []);

  if (!active && life === "running") {
    return (
      <div className="app stopped">
        <div className="stopped-card">
          <h1>CBL Stems</h1>
          <p>CBL Stems is open in another window.</p>
          <p className="buttons" style={{ justifyContent: "center" }}>
            <button className="primary" onClick={() => void api.claimPage(PAGE_ID)}>
              Use it here
            </button>
          </p>
          <p className="muted small-text">You can close this one.</p>
        </div>
      </div>
    );
  }

  if (life !== "running") {
    return (
      <div className="app stopped">
        <div className="stopped-card">
          <h1>CBL Stems</h1>
          {life === "stopping" && <p>Stopping…</p>}
          {life === "restarting" && <p>Restarting… this page reloads by itself.</p>}
          {life === "stopped" && (
            <p>
              CBL Stems has stopped. To use it again, open it from {navigator.platform.startsWith("Win") ? "the Start menu" : "Applications"}.
              You can close this tab.
            </p>
          )}
        </div>
      </div>
    );
  }

  const songSlug = route.startsWith("#/song/") ? decodeURIComponent(route.slice("#/song/".length)) : null;

  return (
    <div className="app">
      {!connected && (
        <div className="banner error">
          {info?.packaged ? (
            <>Lost contact with CBL Stems. Reconnecting… If it was quit, open it again.</>
          ) : (
            <>
              Lost contact with the engine. Is <code>uv run cbl-stems app</code> still running? Reconnecting…
            </>
          )}
        </div>
      )}
      {WEB && !window.isSecureContext && (
        <div className="banner error">
          Speed and key changes only work on the secure address: <a href={location.href.replace(/^http:/, "https:")}>open it with https</a>.
        </div>
      )}
      {infoError && <div className="banner error">Couldn't read engine info: {infoError}</div>}
      {info?.restart_needed && info.packaged && (
        <div className="banner error">
          CBL Stems was updated while it was running.{" "}
          <button className="small primary" onClick={() => quitApp(true)}>
            Restart now
          </button>
        </div>
      )}
      {info?.restart_needed && !info.packaged && (
        <div className="banner error">
          CBL Stems was updated while it was running. In Terminal, stop it (Ctrl+C) and start it again with{" "}
          <code>uv run cbl-stems app</code>, then reload this page. Until then, buttons may do the wrong thing.
        </div>
      )}
      {info?.packaged && !info.settings.welcome_done && route !== "#/models" && !songSlug ? (
        <Welcome info={info} jobs={jobs} onInfoChanged={loadInfo} />
      ) : songSlug ? (
        <SongView key={songSlug} slug={songSlug} info={info} jobs={jobs} />
      ) : route === "#/models" && !WEB ? (
        <Models info={info} jobs={jobs} onInfoChanged={loadInfo} />
      ) : (
        <Library info={info} jobs={jobs} />
      )}
    </div>
  );
}
