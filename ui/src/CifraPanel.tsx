import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Job } from "./api";
import { semitoneLabel, transposeChord, transposeKey, usesFlats } from "./music";
import { useSaved } from "./panels";
import { printHtml, request, WEB } from "./request";

// --- types (cifra.json) ----------------------------------------------------------------
type ChordAt = { c: string; i: number }; // chord name, index in the word where it's played
type Word = { text: string; start: number; end: number; chords?: (string | ChordAt)[] };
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
  match: number | null; // share of pasted words found in the singing
  edited: boolean;
  blocks: Block[];
};
type CifraInfo = {
  cifra: Cifra | null;
  has_words: boolean;
  language: string | null;
  pasted_text: string;
  heard_text: string;
  model_installed: boolean;
};

function chordsOf(w: Word): ChordAt[] {
  return (w.chords ?? []).map((c) => (typeof c === "string" ? { c, i: 0 } : c)).sort((a, b) => a.i - b.i);
}

/** A word cut into pieces, each with the chord played at its start (or none). */
function pieces(w: Word): { chord: string | null; text: string }[] {
  const chs = chordsOf(w);
  if (!chs.length) return [{ chord: null, text: w.text }];
  const out: { chord: string | null; text: string }[] = [];
  if (chs[0].i > 0) out.push({ chord: null, text: w.text.slice(0, chs[0].i) });
  chs.forEach((ch, k) => {
    const end = k + 1 < chs.length ? chs[k + 1].i : w.text.length;
    out.push({ chord: ch.c, text: w.text.slice(Math.min(ch.i, w.text.length), Math.max(end, ch.i)) });
  });
  return out;
}

/** The line written ChordPro-style, chords as shown: "Can[C]tai que o Sal[G]vador". */
function toChordPro(words: Word[], show: (c: string) => string): string {
  return words
    .map((w) => {
      let out = "";
      let last = 0;
      for (const ch of chordsOf(w)) {
        const i = Math.min(ch.i, w.text.length);
        out += w.text.slice(last, i) + `[${show(ch.c)}]`;
        last = i;
      }
      return out + w.text.slice(last);
    })
    .join(" ");
}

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
  chords?: unknown; // the song's chords: when they change (another finder), the cifra is read again
};

// The Chords tab (cifra): lyrics with chords above, in columns, following the song as it plays.
export default function CifraPanel({ slug, jobs, position, offset, transpose, capo, setCapo, onSeek, chords }: Props) {
  const [size, setSize] = useSaved("chordsSize", 20); // px: the words
  const [info, setInfo] = useState<CifraInfo | null>(null);
  const [error, setError] = useState("");
  const [language, setLanguage] = useState("");
  const [pasteOpen, setPasteOpen] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const [copied, setCopied] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    request(`/api/songs/${encodeURIComponent(slug)}/cifra`)
      .then((r) => r.json())
      .then((d: CifraInfo) => {
        setInfo(d);
        if (d.language && !language) setLanguage(d.language);
      })
      .catch((e) => setError(String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);
  useEffect(load, [load, chords]);

  const lyricsJob = jobs.find((j) => j.slug === slug && j.kind === "lyrics" && (j.state === "queued" || j.state === "running"));
  const lyricsDone = jobs.filter((j) => j.slug === slug && j.kind === "lyrics" && j.state === "done").length;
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
      await request("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slugs: [slug], kind: "lyrics", language: language || null }),
      }).then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(new Error(e.detail)))));
    } catch (e) {
      setError(String((e as Error).message));
    }
  }

  async function save(blocks: Block[]) {
    const r = await request(`/api/songs/${encodeURIComponent(slug)}/cifra`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ blocks }),
    });
    if (r.ok) setInfo((i) => (i ? { ...i, cifra: { ...i.cifra!, blocks, edited: true } } : i));
    else setError("Couldn't save the change.");
  }

  async function rebuild() {
    if (cifra?.edited && !confirm("Put the detected chords back? Your chord corrections will be lost.")) return;
    const r = await request(`/api/songs/${encodeURIComponent(slug)}/cifra/rebuild`, { method: "POST" });
    if (r.ok) load();
    else setError((await r.json()).detail);
  }

  async function editLine(bi: number) {
    if (!cifra) return;
    const block = cifra.blocks[bi] as Extract<Block, { type: "line" }>;
    const typed = prompt(
      "Edit the line. Put each chord in [brackets] just before the syllable where it's played, e.g.  Can[C]tai que o Sal[G]vador\n" +
        "You can fix the words too. Empty = remove the line.",
      toChordPro(block.words, show),
    );
    if (typed === null) return;
    const r = await request(`/api/songs/${encodeURIComponent(slug)}/cifra/line/${bi}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chordpro: typed, transpose, capo }),
    });
    if (r.ok) {
      const updated = (await r.json()) as Cifra;
      setInfo((i) => (i ? { ...i, cifra: updated } : i));
    } else setError("Couldn't save the change.");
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
    // Both kinds: formatted (Word, Pages, Google Docs: fixed-width font so the chords stay over
    // their syllables, chords bold in colour) and plain text (WhatsApp, Notes...).
    const base = `/api/songs/${encodeURIComponent(slug)}`;
    const [text, html] = await Promise.all([
      request(`${base}/cifra.txt?${query}`).then((r) => r.text()),
      request(`${base}/cifra.html?${query}`).then((r) => r.text()),
    ]);
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/plain": new Blob([text], { type: "text/plain" }),
          "text/html": new Blob([html], { type: "text/html" }),
        }),
      ]);
    } catch {
      await navigator.clipboard.writeText(text); // a browser without formatted copy
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  async function printChart() {
    const r = await request(`/api/songs/${encodeURIComponent(slug)}/cifra.html?${query}`);
    if (r.ok) printHtml(await r.text(), cifra?.title ?? "Chords");
    else setError((await r.json()).detail);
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
      // columns run left to right: bring the line's column into view
      const r = el.getBoundingClientRect();
      const b = box.getBoundingClientRect();
      if (r.left < b.left || r.right > b.right) box.scrollTo({ left: box.scrollLeft + r.left - b.left - 26, behavior: "smooth" });
    }
  }, [currentLine, editMode]);

  // A mouse wheel turns the columns too.
  const hasBody = !!cifra;
  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const fn = (e: WheelEvent) => {
      if (Math.abs(e.deltaX) >= Math.abs(e.deltaY)) return;
      e.preventDefault();
      el.scrollLeft += e.deltaY;
    };
    el.addEventListener("wheel", fn, { passive: false });
    return () => el.removeEventListener("wheel", fn);
  }, [hasBody]);

  if (!info) return <div className="centre" />;

  return (
    <>
      <div className="tools">
        {!WEB && (
          <>
        <button className={editMode ? "on" : ""} disabled={!cifra} aria-pressed={editMode} onClick={() => setEditMode((m) => !m)} title="Then click a line or an interlude to change its chords and words">
          {editMode ? "Done editing" : "Edit chords"}
        </button>
        <button onClick={() => setPasteOpen(true)}>Lyrics</button>
        <button onClick={rebuild} disabled={!cifra || !info.has_words || !!lyricsJob} title="Start over: the found chords on the current lyrics (your chord edits are dropped)">
          Reset chords
        </button>
          </>
        )}
        <label style={{ marginLeft: WEB ? 0 : 14 }}>
          Capo
          <select value={capo} disabled={!cifra} onChange={(e) => setCapo(Number(e.target.value))}>
            {[0, 1, 2, 3, 4, 5, 6, 7].map((n) => (
              <option key={n} value={n}>
                {n === 0 ? "none" : n}
              </option>
            ))}
          </select>
        </label>
        {shownKey && (
          <span className="muted">
            {capo ? `Play ${shapeKey!.split(" ")[0]} shapes, sounds in ${shownKey}` : `In ${shownKey}`}
            {transpose !== 0 && ` (${semitoneLabel(transpose)})`}
          </span>
        )}
        <span className="spacer" />
        <span className="size" role="group" aria-label="Text size">
          Text size
          <button className="sq" aria-label="Smaller" onClick={() => setSize(Math.max(12, size - 2))}>
            −
          </button>
          <button className="sq" aria-label="Bigger" onClick={() => setSize(Math.min(40, size + 2))}>
            +
          </button>
        </span>
        <button
          onClick={copyText}
          disabled={!cifra}
          style={{ minWidth: 72 }}
          title="Copies the chart with its formatting (chords lined up over the words): paste into Word, Pages or Google Docs; plain text elsewhere"
        >
          {copied ? "Copied" : "Copy"}
        </button>
        {WEB ? (
          <button disabled={!cifra} onClick={() => void printChart()} title="To save a PDF, choose it in the print window">
            Print or PDF
          </button>
        ) : cifra ? (
          <a className="button" href={`/api/songs/${encodeURIComponent(slug)}/cifra.pdf?${query}`} target="_blank" rel="noreferrer">
            PDF
          </a>
        ) : (
          <button disabled>PDF</button>
        )}
      </div>

      {!WEB && cifra?.lyrics_source === "pasted" && cifra.match != null && cifra.match < 0.7 && (
        <div className="cifra-warn">
          Only {Math.round(cifra.match * 100)}% of your lyrics were found in the singing, so the chords can land in the wrong places. If it's a
          different version, open <b>Lyrics</b> and choose <b>Start from what was heard</b>.
        </div>
      )}
      {error && <div className="cifra-warn error-text">{error}</div>}

      {!cifra && lyricsJob && (
        <div className="centre">
          <p>Listening for the lyrics…</p>
        </div>
      )}
      {!cifra && WEB && (
        <div className="centre">
          <p>This song came without a chord chart. The chords are above the tracks on the Stems tab.</p>
        </div>
      )}
      {!cifra && !lyricsJob && !WEB && (
        <div className="centre">
          <p>
            Make a chord chart: the lyrics are heard from the vocals stem, and the detected chords are put above the words.
            {!info.model_installed && " The first time, the lyrics model is downloaded (about 1.6 GB)."}
          </p>
          <div className="row">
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
            <button onClick={() => setPasteOpen(true)}>Paste lyrics</button>
          </div>
          {info.pasted_text && <p className="hint">Your pasted lyrics will be used for the lines; the timings still come from listening.</p>}
        </div>
      )}

      {cifra && (
        <div className={`cifra-body ${editMode ? "editing" : ""}`} ref={bodyRef} style={{ fontSize: size }}>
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
              <div
                key={bi}
                data-block={bi}
                className={`cifra-line ${bi === currentLine ? "now" : ""} ${hasChords ? "" : "no-chords"}`}
                onClick={() => editMode && editLine(bi)}
                title={editMode ? "Edit this line's chords and words" : undefined}
              >
                {b.words.map((w, wi) => (
                  <span
                    key={wi}
                    className="cw"
                    onClick={() => !editMode && onSeek(Math.max(0, w.start - offset - 0.5))}
                    title={editMode ? undefined : "Play from here"}
                  >
                    {pieces(w).map((p, pi) => (
                      <span key={pi} className="cp">
                        <span className="cc">{p.chord ? show(p.chord) : ""}</span>
                        <span className="ct">{p.text}</span>
                      </span>
                    ))}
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
          pasted={info.pasted_text}
          heard={info.heard_text}
          onClose={() => setPasteOpen(false)}
          onSaved={(needsTranscription) => {
            setPasteOpen(false);
            if (needsTranscription) void findLyrics();
            load();
          }}
        />
      )}
    </>
  );
}

function PasteDialog({
  slug,
  pasted,
  heard,
  onClose,
  onSaved,
}: {
  slug: string;
  pasted: string;
  heard: string;
  onClose: () => void;
  onSaved: (needsTranscription: boolean) => void;
}) {
  // Start from your own lyrics if you pasted some, otherwise from what was heard (easiest to correct).
  const [text, setText] = useState(pasted || heard);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(value = text) {
    setBusy(true);
    try {
      const r = await api.pasteLyrics(slug, value);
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
          Correct the words and the line breaks{heard ? " of what was heard" : ""}, or paste your own, <b>as they're sung in this
          recording</b> (repeats written out: another version's lyrics won't line up). Lines like <code>[Refrão]</code> become
          headings; a blank line starts a new verse. Timings still come from listening to the vocals.
        </p>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={16} placeholder={"[Verso 1]\nNoite feliz, noite de paz\n…"} />
        {error && <p className="error-text">{error}</p>}
        <div className="buttons">
          {heard && (
            <button
              className="ghost"
              disabled={busy}
              onClick={() => (pasted ? save("") : setText(heard))}
              title="Forget your own lyrics and go back to what Whisper heard"
            >
              Start from what was heard
            </button>
          )}
          <div className="spacer" />
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={busy || !text.trim()} onClick={() => save()}>
            {busy ? "Saving…" : "Use these lyrics"}
          </button>
        </div>
      </div>
    </div>
  );
}
