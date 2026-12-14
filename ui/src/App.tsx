import { useCallback, useEffect, useState } from "react";
import { api, type EngineInfo } from "./api";
import Library from "./Library";
import Models from "./Models";
import SongView from "./SongView";
import { useJobs } from "./useJobs";

// Three screens, chosen by the address: #/ is the library, #/song/<slug> is a song, #/models the models.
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
  const { jobs, connected } = useJobs();
  const [info, setInfo] = useState<EngineInfo | null>(null);
  const [infoError, setInfoError] = useState("");

  const loadInfo = useCallback(() => {
    api.info().then(setInfo).catch((e) => setInfoError(String(e.message ?? e)));
  }, []);
  useEffect(loadInfo, [loadInfo]);

  const songSlug = route.startsWith("#/song/") ? decodeURIComponent(route.slice("#/song/".length)) : null;

  return (
    <div className="app">
      {!connected && (
        <div className="banner error">
          Lost contact with the engine. Is <code>uv run cbl-stems app</code> still running? Reconnecting…
        </div>
      )}
      {infoError && <div className="banner error">Couldn't read engine info: {infoError}</div>}
      {info?.restart_needed && (
        <div className="banner error">
          CBL Stems was updated while it was running. In Terminal, stop it (Ctrl+C) and start it again with{" "}
          <code>uv run cbl-stems app</code>, then reload this page. Until then, buttons may do the wrong thing.
        </div>
      )}
      {songSlug ? (
        <SongView key={songSlug} slug={songSlug} info={info} jobs={jobs} />
      ) : route === "#/models" ? (
        <Models info={info} jobs={jobs} onInfoChanged={loadInfo} />
      ) : (
        <Library info={info} jobs={jobs} />
      )}
    </div>
  );
}
