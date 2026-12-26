import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { stemColour, type Job } from "./api";
import { FileLink, request } from "./request";
import { useTheme } from "./theme";
import { fullName, kindOf, shortName } from "./tracks";

// The Scores tab (M8): a stem's notes as sheet music, drawn by alphaTab from the MusicXML the
// engine writes (score.py). The cursor follows what you hear; clicking a note jumps there.

type ScoreData = {
  musicxml: string;
  stem: string;
  engine: string;
  metre: string;
  key: string | null;
  bars: number;
  first_bar: number;
  first_beat: number; // grid beat where the score's first bar starts
  beat_ticks: number; // alphaTab ticks per beat
  beats: number[]; // song times of the grid's beats, from beat -beats_offset
  beats_offset: number;
  has_tab?: boolean;
};
type BeatBox = { tick: number; x: number; y: number; h: number; system: number };

const SCORE_KINDS = ["vocals", "piano", "guitar", "bass"];
/** Whether a stem (or a split stem's part) can be written as a score. */
export const hasScore = (track: string): boolean => SCORE_KINDS.includes(kindOf(track));
const ENGINE_NAMES: Record<string, string> = {
  basic_pitch: "Basic Pitch",
  transkun: "Transkun",
  bytedance: "ByteDance",
  "aria-amt": "Aria-AMT",
};
const SIMPLIFY = ["Detailed", "Simple", "Very simple"];
const BARS = [-1, 2, 3, 4, 5, 6, 8]; // bars per line (-1: as many as fit)
const SAVED = "cbl-stems.score";

type Props = {
  open: boolean; // the tab is on screen
  slug: string;
  jobs: Job[];
  stems: string[]; // the run's stems
  position: number; // what you hear (run time)
  offset: number; // run.start: run time + offset = song time
  transpose: number;
  metre: string | null; // the time signature chosen in the info strip (null = detected)
  onSeek: (t: number) => void; // run time
  focus?: { stem: string; n: number } | null; // a track's score button: show this one
  onFindNotes: () => void; // the dialog that asks which tracks
};

/** Linear interpolation over a sorted array (like numpy.interp). */
function interp(x: number, xs: number[], ys: number[]): number {
  if (!xs.length) return 0;
  if (x <= xs[0]) return ys[0] + ((x - xs[0]) * (ys[1] - ys[0])) / (xs[1] - xs[0] || 1);
  const n = xs.length - 1;
  if (x >= xs[n]) return ys[n] + ((x - xs[n]) * (ys[n] - ys[n - 1])) / (xs[n] - xs[n - 1] || 1);
  let lo = 0;
  let hi = n;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] <= x) lo = mid;
    else hi = mid;
  }
  return ys[lo] + ((x - xs[lo]) * (ys[hi] - ys[lo])) / (xs[hi] - xs[lo] || 1);
}

export default function ScorePanel({ open, slug, jobs, stems, position, offset, transpose, metre, onSeek, focus, onFindNotes }: Props) {
  useTheme(); // the stems' colours
  const saved = useMemo(() => {
    try {
      return JSON.parse(localStorage.getItem(SAVED) ?? "{}") as {
        stem?: string;
        simplify?: number;
        scale?: number;
        tab?: boolean;
        bars?: number;
      };
    } catch {
      return {};
    }
  }, []);
  const [wanted, setStem] = useState((focus && hasScore(focus.stem) ? focus.stem : saved.stem) ?? "vocals");
  useEffect(() => {
    if (focus && hasScore(focus.stem)) setStem(focus.stem);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.n]);
  // the one asked for if this song has it, else the first that has a score
  // (a split stem's parts are offered in its place: each guitar, the piano of the keys...)
  const choices = stems.filter(hasScore);
  const stem = choices.includes(wanted) ? wanted : (choices[0] ?? wanted);
  const [simplify, setSimplify] = useState(saved.simplify ?? 1);
  const [scale, setScale] = useState(saved.scale ?? 0.9);
  const [tab, setTab] = useState(saved.tab ?? false); // bass: tab under the notation
  const [bars, setBars] = useState(saved.bars ?? -1);
  const tabRef = useRef(tab);
  tabRef.current = tab;
  const [data, setData] = useState<ScoreData | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rendering, setRendering] = useState(false);
  const host = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const cursor = useRef<HTMLDivElement>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const apiRef = useRef<any>(null);
  const boxes = useRef<BeatBox[]>([]);
  const lastSystem = useRef(-1);
  const userScrolled = useRef(0);

  useEffect(() => {
    try {
      localStorage.setItem(SAVED, JSON.stringify({ stem: wanted, simplify, scale, tab, bars }));
    } catch {
      /* not remembered */
    }
  }, [wanted, simplify, scale, tab, bars]);

  // notes found since: fetch the score again
  const notesDone = jobs.filter((j) => j.slug === slug && (j.kind === "notes" || j.kind === "analyse") && j.state === "done").length;

  const findingNotes = jobs.some((j) => j.slug === slug && j.kind === "notes" && (j.state === "queued" || j.state === "running"));
  const fetched = useRef("");
  useEffect(() => {
    // Coming back to the tab with nothing changed: the score is still there.
    const want = [slug, stem, simplify, transpose, metre, notesDone].join("|");
    if (!open || !choices.length || fetched.current === want) return;
    fetched.current = want;
    setBusy(true);
    setError("");
    const q = new URLSearchParams({ simplify: String(simplify), transpose: String(transpose) });
    if (metre) q.set("metre", metre);
    request(`/api/songs/${encodeURIComponent(slug)}/score/${encodeURIComponent(stem)}?${q}`)
      .then(async (r) => {
        if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText);
        return r.json();
      })
      .then((d: ScoreData) => fetched.current === want && setData(d))
      .catch((e) => {
        if (fetched.current !== want) return;
        setData(null);
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => fetched.current === want && setBusy(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, slug, stem, simplify, transpose, metre, notesDone]);

  // song time <-> alphaTab tick
  const tickAt = useCallback(
    (songTime: number) => {
      if (!data) return 0;
      const idx = data.beats.map((_, i) => i);
      const beat = interp(songTime, data.beats, idx) - data.beats_offset;
      return (beat - data.first_beat) * data.beat_ticks;
    },
    [data],
  );
  const timeAt = useCallback(
    (tick: number) => {
      if (!data) return 0;
      const beat = tick / data.beat_ticks + data.first_beat + data.beats_offset;
      return interp(beat, data.beats.map((_, i) => i), data.beats);
    },
    [data],
  );

  // draw with alphaTab (loaded the first time the tab opens)
  const drawn = useRef<unknown[]>([]);
  useEffect(() => {
    if (!open || !data || !host.current) return;
    const want = [data, scale, bars, tab];
    if (apiRef.current && want.every((x, i) => x === drawn.current[i])) return;
    drawn.current = want;
    let cancelled = false;
    setRendering(true);
    (async () => {
      const alphaTab = await import("@coderline/alphatab");
      if (cancelled || !host.current) return;
      if (!apiRef.current) {
        apiRef.current = new alphaTab.AlphaTabApi(host.current, {
          core: { fontDirectory: new URL("alphatab/font/", document.baseURI.split("#")[0]).href, useWorkers: false, engine: "svg" },
          display: { layoutMode: alphaTab.LayoutMode.Page, scale, barsPerRow: bars },
          notation: { elements: { guitarTuning: false } },
          player: { playerMode: alphaTab.PlayerMode.Disabled },
        } as never);
        // notation always; the bass tab when asked for (the MusicXML carries the strings and frets)
        apiRef.current.scoreLoaded.on((score: { tracks: { staves: { tuning: number[]; showStandardNotation: boolean; showTablature: boolean }[] }[] }) => {
          for (const t of score.tracks)
            for (const st of t.staves) {
              st.showStandardNotation = true;
              st.showTablature = tabRef.current && st.tuning.length > 0;
            }
        });
        apiRef.current.renderFinished.on(() => {
          collectBoxes();
          setRendering(false);
        });
        apiRef.current.error.on((e: unknown) => {
          setError(`The score couldn't be drawn: ${String((e as Error)?.message ?? e)}`);
          setRendering(false);
        });
        apiRef.current.beatMouseDown.on((beat: { absolutePlaybackStart: number }) => {
          onSeekRef.current(timeAtRef.current(beat.absolutePlaybackStart) - offsetRef.current);
        });
      } else {
        apiRef.current.settings.display.scale = scale;
        apiRef.current.settings.display.barsPerRow = bars;
        apiRef.current.updateSettings();
      }
      apiRef.current.load(new TextEncoder().encode(data.musicxml));
    })().catch((e) => {
      setError(`The score couldn't be drawn: ${String(e?.message ?? e)}`);
      setRendering(false);
    });
    return () => {
      cancelled = true;
    };
  }, [open, data, scale, bars, tab]);

  // the latest callbacks for alphaTab's events (registered once)
  const onSeekRef = useRef(onSeek);
  const timeAtRef = useRef(timeAt);
  const offsetRef = useRef(offset);
  onSeekRef.current = onSeek;
  timeAtRef.current = timeAt;
  offsetRef.current = offset;

  useEffect(
    () => () => {
      apiRef.current?.destroy();
      apiRef.current = null;
    },
    [],
  );
  function collectBoxes() {
    const lookup = apiRef.current?.boundsLookup;
    const out: BeatBox[] = [];
    if (lookup) {
      lookup.staffSystems.forEach((sys: { bars: { bars: { beats: { beat: { absolutePlaybackStart: number }; visualBounds: { x: number }; barBounds: { masterBarBounds: { visualBounds: { y: number; h: number } } } }[] }[] }[] }, si: number) => {
        for (const mb of sys.bars)
          for (const bar of mb.bars)
            for (const bb of bar.beats) {
              const r = bb.barBounds.masterBarBounds.visualBounds;
              out.push({ tick: bb.beat.absolutePlaybackStart, x: bb.visualBounds.x, y: r.y, h: r.h, system: si });
            }
      });
    }
    out.sort((a, b) => a.tick - b.tick);
    boxes.current = out;
    lastSystem.current = -1;
  }

  // the cursor: between the beat being heard and the next one
  useEffect(() => {
    const el = cursor.current;
    const list = boxes.current;
    if (!open || !el || !data || !list.length || rendering) return;
    const tick = tickAt(position + offset);
    let lo = 0;
    let hi = list.length - 1;
    if (tick < list[0].tick || tick > list[hi].tick + 4 * data.beat_ticks) {
      el.style.display = "none";
      return;
    }
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (list[mid].tick <= tick) lo = mid;
      else hi = mid;
    }
    const a = list[tick >= list[hi].tick ? hi : lo];
    const b = list[(tick >= list[hi].tick ? hi : lo) + 1];
    let x = a.x;
    if (b && b.system === a.system && b.tick > a.tick) x = a.x + ((tick - a.tick) / (b.tick - a.tick)) * (b.x - a.x);
    el.style.display = "block";
    el.style.transform = `translate(${x}px, ${a.y}px)`;
    el.style.height = `${a.h}px`;
    // keep the line being heard in view (unless you've just scrolled yourself)
    const sc = scroller.current;
    if (sc && a.system !== lastSystem.current && Date.now() - userScrolled.current > 4000) {
      lastSystem.current = a.system;
      const top = a.y - 30;
      if (top < sc.scrollTop || a.y + a.h > sc.scrollTop + sc.clientHeight) sc.scrollTo({ top, behavior: "smooth" });
    }
  }, [open, position, offset, data, rendering, tickAt]);

  const q = new URLSearchParams({ simplify: String(simplify), transpose: String(transpose) });
  if (metre) q.set("metre", metre);

  const engine = data ? (ENGINE_NAMES[data.engine] ?? data.engine.replace("muscriptor-", "MuScriptor ")) : "";
  return (
    <>
      <div className="tools">
        <div className="set">
        {choices.map((s) => (
          <button
            key={s}
            className={`chip ${stem === s ? "picked" : ""}`}
            style={{ "--c": stemColour(s) } as CSSProperties}
            aria-pressed={stem === s}
            onClick={() => setStem(s)}
          >
            <span className="name">{shortName(s)}</span>
          </button>
        ))}
        {stem === "bass" && (
          <label className="check-line" title="B E A D G tab under the notes, with frets chosen to keep the hand moving little">
            <input type="checkbox" checked={tab} onChange={(e) => setTab(e.target.checked)} /> Tab, 5 strings
          </label>
        )}
        </div>
        <div className="set right">
        <label title="How exactly the rhythm is written: Simple and Very simple round it off and drop very short notes">
          Rhythm
          <select value={simplify} onChange={(e) => setSimplify(Number(e.target.value))}>
            {SIMPLIFY.map((label, i) => (
              <option key={label} value={i}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Bars per line
          <select value={bars} onChange={(e) => setBars(Number(e.target.value))}>
            {BARS.map((n) => (
              <option key={n} value={n}>
                {n < 0 ? "Auto" : n}
              </option>
            ))}
          </select>
        </label>
        <span className="size" role="group" aria-label="Size of the notes">
          Size
          <button className="sq" aria-label="Smaller" onClick={() => setScale((s) => Math.max(0.5, Math.round((s - 0.1) * 10) / 10))}>
            −
          </button>
          <button className="sq" aria-label="Bigger" onClick={() => setScale((s) => Math.min(1.6, Math.round((s + 0.1) * 10) / 10))}>
            +
          </button>
        </span>
        {data ? (
          <FileLink
            url={`/api/songs/${encodeURIComponent(slug)}/score/${encodeURIComponent(stem)}.musicxml?${q}`}
            title="Open it in MuseScore (free) to fix details"
          >
            MusicXML
          </FileLink>
        ) : (
          <button disabled>MusicXML</button>
        )}
        <button disabled={!data} onClick={() => apiRef.current?.print()} title="To save a PDF, choose it in the print window">
          Print or PDF
        </button>
        </div>
      </div>
      {(busy || rendering) && <div className="score-wait">Writing the score…</div>}
      <div
        className="score-scroll"
        ref={scroller}
        onWheel={() => (userScrolled.current = Date.now())}
        onTouchMove={() => (userScrolled.current = Date.now())}
      >
        {error && (
          <div className="centre">
            {/^Find the .* notes first/.test(error) ? (
              <>
                <p>A score is written from the notes, and there are none for the {fullName(stem)} yet.</p>
                <button className="primary" disabled={!!findingNotes} onClick={onFindNotes}>
                  {findingNotes ? "Finding notes…" : "Find notes"}
                </button>
              </>
            ) : (
              <p className="error-text">{error}</p>
            )}
          </div>
        )}
        <div className="score-paper" style={error ? { visibility: "hidden", position: "absolute" } : undefined}>
          <div ref={host} className="score-host" />
          <div ref={cursor} className="score-cursor" />
        </div>
        {data && !error && (
          <p className="muted small-text score-note">
            {data.key ?? ""}, {data.metre}. Notes from {engine}, written on the song's beat grid: check them by ear. Bass is written an octave
            up, as bass parts are, and so is a low voice; piano is on two staves, split at middle C; guitar is rhythm slashes under the chord
            names. Click a note to go there.
          </p>
        )}
      </div>
    </>
  );
}
