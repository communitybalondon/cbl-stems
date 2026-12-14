import { useEffect, useState } from "react";
import { api, type EngineInfo } from "./api";
import Library from "./Library";
import SongView from "./SongView";
import { useJobs } from "./useJobs";

// Two screens, chosen by the address: #/ is the library, #/song/<slug> is a song.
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

  useEffect(() => {
    api.info().then(setInfo).catch((e) => setInfoError(String(e.message ?? e)));
  }, []);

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
      ) : (
        <Library info={info} jobs={jobs} />
      )}
    </div>
  );
}
