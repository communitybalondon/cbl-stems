import { useEffect, useState, type CSSProperties } from "react";
import { api, stemColour, type NotesMeta } from "./api";
import { fullName } from "./tracks";

/** Which tracks to find notes for (piano roll, scores, MIDI). Uses each track's preferred engine;
 *  "Notes from" on the piano roll is for trying the others. */
export default function FindNotesDialog({ slug, tracks, onClose }: { slug: string; tracks: string[]; onClose: () => void }) {
  const [meta, setMeta] = useState<NotesMeta | null>(null);
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.notes(slug).then(
      (m) => {
        setMeta(m);
        setTicked(new Set(tracks.filter((t) => !m.available.includes(t)))); // the ones without notes
      },
      (e) => setError(String(e.message ?? e)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);

  const engine = (id?: string) => meta?.catalogue.find((e) => e.id === id);
  const chosen = tracks.filter((t) => ticked.has(t));
  function about(track: string): string {
    const preferred = engine(meta?.defaults?.[track]);
    const has = meta?.engines[track] ?? [];
    const name = preferred?.ready === false ? `${preferred.name} if it can run here, else Basic Pitch` : (preferred?.name ?? "Basic Pitch");
    if (has.length) return `Already found with ${engine(meta?.chosen[track] ?? has[0])?.name ?? has[0]}. Tick to find them again with ${name}.`;
    return meta?.at_once?.includes(track) ? `${name}, ready at once` : name;
  }

  async function start() {
    setBusy(true);
    setError("");
    try {
      const res = await api.findNotes(slug, chosen);
      if (res.added.length) onClose();
      else setError("This song is busy with something else. Try again when that's done.");
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  }

  const toggle = (t: string) =>
    setTicked((prev) => {
      const next = new Set(prev);
      if (!next.delete(t)) next.add(t);
      return next;
    });

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label="Find notes">
        <h2>Find notes</h2>
        <p>Which tracks? Their notes are for the piano roll, the scores and MIDI files.</p>
        <div className="note-tracks">
          {tracks.map((t) => (
            <label key={t} className="chip">
              <input type="checkbox" disabled={!meta} checked={ticked.has(t)} onChange={() => toggle(t)} />
              <span className="swatch" style={{ "--c": stemColour(t) } as CSSProperties} />
              <strong className="name">{fullName(t)}</strong>
              <span className="muted small-text">{meta && about(t)}</span>
            </label>
          ))}
        </div>
        <div className="row">
          <button className="small" disabled={!meta} onClick={() => setTicked(new Set(tracks))}>
            All
          </button>
          <button className="small" disabled={!meta} onClick={() => setTicked(new Set())}>
            None
          </button>
        </div>
        <p className="hint">It can take a few minutes per track, less on a fast computer. You can keep playing the song.</p>
        {error && <p className="error-text">{error}</p>}
        <div className="buttons">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!meta || busy || !chosen.length} onClick={() => void start()}>
            {chosen.length ? `Find notes for ${chosen.length} ${chosen.length === 1 ? "track" : "tracks"}` : "Find notes"}
          </button>
        </div>
      </div>
    </div>
  );
}
