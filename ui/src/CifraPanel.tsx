import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Job } from "./api";
import { semitoneLabel, transposeChord, transposeKey, usesFlats } from "./music";
import { JobProgress } from "./SeparateDialog";

// --- types (cifra.json) ----------------------------------------------------------------
type Word = { text: string; start: number; end: number; chords?: string[] };
type Block =
  | { type: "section"; text: string }
  | { type: "break" }
  | { type: "instrumental"; chords: string[] }
  | { type: "line"; words: Word[] };
export type Cifra = {
  title: string;
  key: string | null;
  bpm: number | null;
  time_signature: string | null;
  lyrics_source: "pasted" | "whisper";
  edited: boolean;
  blocks: Block[];
};
type CifraInfo = { cifra: Cifra | null; has_words: boolean; language: string | null; pasted_text: string; model_installed: boolean };

const LANGUAGES = [
  ["", "Detect language"],
  ["pt", "Português"],
  ["en", "English"],
  ["es", "Español"],
];

type Props = {
  slug: string;
  jobs: Job[];
  position: number; // seconds, song time (what you hear)
  offset: number; // run.start: an excerpt starts later in the song
  transpose: number;
  capo: number;
  setCapo: (n: number) => void;
  onSeek: (t: number) => void;
};

// The cifra: lyrics with chords above, following the song as it plays.
export default function CifraPanel({ slug, jobs, position, offset, transpose, capo, setCapo, onSeek }: Props) {
  const [info, setInfo] = useState<CifraInfo | null>(null);
  const [error, setError] = useState("");
  const [language, setLanguage] = useState("");
  const [pasteOpen, setPasteOpen] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const [copied, setCopied] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    fetch(`/api/songs/${encodeURIComponent(slug)}/cifra`)
      .then((r) => r.json())
      .then((d: CifraInfo) => {
        setInfo(d);
        if (d.language && !language) setLanguage(d.language);
      })
      .catch((e) => setError(String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);
  useEffect(load, [load]);

  const lyricsJob = jobs.find((j) => j.slug === slug && j.kind === "lyrics" && (j.state === "queued" || j.state === "running"));
  const lyricsDone = jobs.filter((j) => j.slug === slug && j.kind === "lyrics" && j.state === "done").length;
  const failed = [...jobs].reverse().find((j) => j.slug === slug && j.kind === "lyrics" && j.state === "failed");
  useEffect(() => {
    if (lyricsDone) load();
  }, [lyricsDone, load]);

  const cifra = info?.cifra ?? null;
  const shownKey = cifra?.key ? transposeKey(cifra.key, transpose) : null;
  const shapeKey = shownKey && capo ? transposeKey(shownKey, -capo) : shownKey;
  const flats = usesFlats(shapeKey);
  const show = (c: string) => transposeChord(c, transpose - capo, flats);
  // typing a chord as shown -> store it in the original key
  const unshow = (c: string) => transposeChord(c, -(transpose - capo), usesFlats(cifra?.key));

  async function findLyrics() {
    setError("");
    try {
      await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slugs: [slug], kind: "lyrics", language: language || null }),
      }).then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(new Error(e.detail)))));
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  async function save(blocks: Block[]) {
    const r = await fetch(`/api/songs/${encodeURIComponent(slug)}/cifra`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ blocks }),
    });
    if (r.ok) setInfo((i) => (i ? { ...i, cifra: { ...i.cifra!, blocks, edited: true } } : i));
    else setError("Couldn't save the change.");
  }

  async function rebuild() {
    if (cifra?.edited && !confirm("Rebuild from the audio? Your chord corrections will be lost.")) return;
    const r = await fetch(`/api/songs/${encodeURIComponent(slug)}/cifra/rebuild`, { method: "POST" });
    if (r.ok) load();
    else setError((await r.json()).detail);
  }

  function editWord(bi: number, wi: number) {
    if (!cifra) return;
    const block = cifra.blocks[bi] as Extract<Block, { type: "line" }>;
    const word = block.words[wi];
    const current = (word.chords ?? []).map(show).join(" ");
    const typed = prompt(`Chord(s) over "${word.text}" (empty = none):`, current);
    if (typed === null) return;
    const chords = typed.split(/\s+/).filter(Boolean).map(unshow);
    const blocks = cifra.blocks.map((b, i) =>
      i !== bi ? b : { ...block, words: block.words.map((w, k) => (k === wi ? { ...w, chords } : w)) },
    );
    void save(blocks);
  }

  function editInstrumental(bi: number) {
    if (!cifra) return;
    const block = cifra.blocks[bi] as Extract<Block, { type: "instrumental" }>;
    const typed = prompt("Chords of this instrumental part (empty = remove it):", block.chords.map(show).join(" "));
    if (typed === null) return;
    const chords = typed.replace(/\|/g, " ").split(/\s+/).filter(Boolean).map(unshow);
    const blocks = chords.length
      ? cifra.blocks.map((b, i) => (i === bi ? { ...block, chords } : b))
      : cifra.blocks.filter((_, i) => i !== bi);
    void save(blocks);
  }

  const query = `transpose=${transpose}&capo=${capo}`;
  async function copyText() {
    const text = await fetch(`/api/songs/${encodeURIComponent(slug)}/cifra.txt?${query}`).then((r) => r.text());
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  // The line being sung now (to highlight it and keep it in view).
  const songTime = position + offset;
  let currentLine = -1;
  cifra?.blocks.forEach((b, i) => {
    if (b.type === "line" && b.words.length && songTime >= b.words[0].start - 0.3 && songTime <= b.words[b.words.length - 1].end + 0.6)
      currentLine = i;
  });
  useEffect(() => {
    if (currentLine < 0 || editMode) return;
    const el = bodyRef.current?.querySelector(`[data-block="${currentLine}"]`) as HTMLElement | null;
    const box = bodyRef.current;
    if (el && box) {
      const top = el.offsetTop - box.offsetTop;
      if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 60) box.scrollTo({ top: top - 40, behavior: "smooth" });
    }
  }, [currentLine, editMode]);

  if (!info) return <section className="cifra-panel muted">Loading the cifra…</section>;

  return (
    <section className="cifra-panel">
      <div className="cifra-bar">
        <h2>Cifra</h2>
        {cifra && shownKey && (
          <span className="muted small-text">
            {shownKey}
            {transpose !== 0 && ` (${semitoneLabel(transpose)})`}
          </span>
        )}
        <div className="spacer" />
        {cifra && (
          <>
            <label className="muted small-text">
              Capo{" "}
              <select value={capo} onChange={(e) => setCapo(Number(e.target.value))}>
                {[0, 1, 2, 3, 4, 5, 6, 7].map((n) => (
                  <option key={n} value={n}>
                    {n === 0 ? "none" : n}
                    {n > 0 && shownKey ? ` (${transposeKey(shownKey, -n).split(" ")[0]} shapes)` : ""}
                  </option>
                ))}
              </select>
            </label>
            <button className={`small ${editMode ? "accent-btn" : ""}`} onClick={() => setEditMode((m) => !m)} title="Click words and interludes to change their chords">
              {editMode ? "Done editing" : "Edit chords"}
            </button>
            <button className="small" onClick={() => setPasteOpen(true)}>
              Lyrics…
            </button>
            <button className="small" onClick={copyText} title="Plain text, chords above the words">
              {copied ? "Copied" : "Copy text"}
            </button>
            <a className="button small" href={`/api/songs/${encodeURIComponent(slug)}/cifra.pdf?${query}`} target="_blank" rel="noreferrer">
              PDF
            </a>
            <button className="small ghost" onClick={rebuild} disabled={!info.has_words || !!lyricsJob} title="Make the cifra again from the lyrics and the detected chords">
              Rebuild
            </button>
          </>
        )}
      </div>

      {lyricsJob && <JobProgress job={lyricsJob} showTitle={false} />}
      {failed && !lyricsJob && <div className="error-text">Finding lyrics failed: {failed.error}</div>}
      {error && <div className="error-text">{error}</div>}

      {!cifra && !lyricsJob && (
        <div className="cifra-empty">
          <p>
            Make a chord chart: the lyrics are heard from the vocals stem, and the detected chords are put above the words.
            {!info.model_installed && " The first time, the lyrics model is downloaded (about 1.6 GB)."}
          </p>
          <div className="buttons left">
            <select value={language} onChange={(e) => setLanguage(e.target.value)}>
              {LANGUAGES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            <button className="primary" onClick={findLyrics}>
              Find lyrics
            </button>
            <button onClick={() => setPasteOpen(true)}>Paste lyrics…</button>
          </div>
          {info.pasted_text && <p className="hint">Your pasted lyrics will be used for the lines; the timings still come from listening.</p>}
        </div>
      )}

      {cifra && (
        <div className={`cifra-body ${editMode ? "editing" : ""}`} ref={bodyRef}>
          {cifra.blocks.map((b, bi) => {
            if (b.type === "section") return <h3 key={bi} data-block={bi}>{b.text}</h3>;
            if (b.type === "break") return <div key={bi} className="cifra-break" />;
            if (b.type === "instrumental")
              return (
                <div key={bi} data-block={bi} className="cifra-inst" onClick={() => editMode && editInstrumental(bi)}>
                  | {b.chords.map(show).join(" | ")} |
                </div>
              );
            const hasChords = b.words.some((w) => w.chords?.length);
            return (
              <div key={bi} data-block={bi} className={`cifra-line ${bi === currentLine ? "now" : ""} ${hasChords ? "" : "no-chords"}`}>
                {b.words.map((w, wi) => (
                  <span
                    key={wi}
                    className="cw"
                    onClick={() => (editMode ? editWord(bi, wi) : onSeek(Math.max(0, w.start - offset - 0.5)))}
                    title={editMode ? "Change the chord here" : "Play from here"}
                  >
                    <span className="cc">{(w.chords ?? []).map(show).join(" ")}</span>
                    <span className="ct">{w.text}</span>
                  </span>
                ))}
              </div>
            );
          })}
        </div>
      )}

      {pasteOpen && (
        <PasteDialog
          slug={slug}
          initial={info.pasted_text}
          onClose={() => setPasteOpen(false)}
          onSaved={(needsTranscription) => {
            setPasteOpen(false);
            if (needsTranscription) void findLyrics();
            load();
          }}
        />
      )}
    </section>
  );
}

function PasteDialog({
  slug,
  initial,
  onClose,
  onSaved,
}: {
  slug: string;
  initial: string;
  onClose: () => void;
  onSaved: (needsTranscription: boolean) => void;
}) {
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    setBusy(true);
    try {
      const r = await api.pasteLyrics(slug, text);
      onSaved(r.needs_transcription);
    } catch (e) {
      setError(String((e as Error).message));
      setBusy(false);
    }
  }
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-label="Lyrics">
        <h2>Lyrics</h2>
        <p className="hint">
          Paste the lyrics as they are sung, one line per line, with repeats written out. Lines like <code>[Refrão]</code>{" "}
          become section headings; a blank line starts a new verse. The app still listens to the vocals to find when each word
          is sung, and puts the chords above.
        </p>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={16} placeholder={"[Verso 1]\nNoite feliz, noite de paz\n…"} />
        {error && <p className="error-text">{error}</p>}
        <div className="buttons">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={busy || !text.trim()} onClick={save}>
            {busy ? "Saving…" : "Use these lyrics"}
          </button>
        </div>
      </div>
    </div>
  );
}
