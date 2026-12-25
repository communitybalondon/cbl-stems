import { useEffect, useState } from "react";
import { api, formatDuration, type Run } from "./api";
import { GROUPS, type Group } from "./tracks";

const LOOK_FOR: [string, string][] = [
  ["piano", "Piano"],
  ["organ", "Organ"],
  ["synth", "Synth"],
  ["digital-piano", "Electric piano"],
];

type Props = { slug: string; run: Run; group: Group; onClose: () => void };

// Split the guitar or the keys further. Slow (one model per instrument), so it says how long it takes first.
export default function SplitDialog({ slug, run, group, onClose }: Props) {
  const before = run.splits?.[group];
  const [look, setLook] = useState<Set<string>>(new Set(before?.looked_for ?? GROUPS[group].models));
  const [models, setModels] = useState<{ installed: string[]; size_mb: number } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.splitModels().then(setModels).catch(() => {});
  }, []);

  const wanted = group === "guitar" ? GROUPS.guitar.models : GROUPS.keys.models.filter((m) => look.has(m));
  const todo = wanted.filter((m) => !run.heard?.[group]?.includes(m));
  const download = models ? todo.filter((m) => !models.installed.includes(m)).length * models.size_mb : 0;
  // One instrument takes about as long as separating the whole song did here (measured: 1.05 times).
  const seconds = run.separate_seconds ? todo.length * run.separate_seconds * 1.05 : null;

  async function start() {
    setBusy(true);
    setError("");
    try {
      const res = await api.split(slug, run.name, group, group === "keys" ? wanted : null);
      if (res.added.length === 0) setError("This song is busy with something else. Try again when that's done.");
      else onClose();
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  }

  const toggle = (m: string) =>
    setLook((prev) => {
      const next = new Set(prev);
      if (next.has(m)) next.delete(m);
      else next.add(m);
      return next;
    });

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label={`Split the ${GROUPS[group].name}`}>
        <h2>Split the {GROUPS[group].name}</h2>
        {group === "guitar" ? (
          <p>The guitar track opens up into electric and acoustic guitar.</p>
        ) : (
          <>
            <p>Piano and Other are split together. Tick what plays in this song; everything else goes into Rest.</p>
            <div className="split-looks">
              {LOOK_FOR.map(([id, label]) => (
                <label key={id} className="check-line">
                  <input type="checkbox" checked={look.has(id)} onChange={() => toggle(id)} /> {label}
                  {run.heard?.keys?.includes(id) && <span className="muted small-text">already found</span>}
                </label>
              ))}
            </div>
            <p className="hint">Leave out what the song doesn't have: a synth that isn't there can take some of the organ.</p>
          </>
        )}
        <p className="muted">
          {wanted.length === 0
            ? "Tick at least one instrument."
            : todo.length === 0
              ? "Takes a few seconds: these were found before."
              : seconds
                ? `Takes about ${formatDuration(Math.max(60, Math.round(seconds / 60) * 60)).replace(" 00 s", "")} on this computer. You can keep playing the song.`
                : "Takes a few minutes per instrument. You can keep playing the song."}
          {download > 0 && ` Downloads ${download} MB first (once).`}
        </p>
        {error && <p className="error-text">{error}</p>}
        <div className="buttons">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={busy || wanted.length === 0} onClick={() => void start()}>
            Split
          </button>
        </div>
      </div>
    </div>
  );
}
