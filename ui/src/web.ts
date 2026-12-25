// The web version's "engine": answers the same addresses the app asks (/api/...), but from the
// files made by Export for web (src/cbl_stems/web_export.py) next to the page. Nothing is sent
// anywhere: levels, loops and settings are remembered in this browser.
import type { Analysis, Mixer, Project, Run, Song } from "./api";

type Summary = {
  slug: string;
  title: string;
  duration: number | null;
  exported: string;
  stems: number;
  bpm: number | null;
  steady: boolean | null;
  time_signature: string | null;
  key: string | null;
  transpose: number;
  lyrics: string[];
};
type SongFile = {
  format: number;
  exported: string;
  samples: Record<string, number>;
  song: { slug: string; title: string; duration: number | null; runs: Run[]; run: string; project: Project & { mixer: Mixer }; analysis_full: Analysis | null };
  notes: { engines: Record<string, string>; pitched: string[]; names: Record<string, string> };
  cifra: { cifra: unknown; language: string | null };
};
type Pack = { midi: Record<string, string>; scores?: Record<string, { musicxml: string; error?: string }> };

const enc = encodeURIComponent;
const folder = (slug: string) => `songs/${enc(slug)}`;
const reply = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
const refuse = (detail: string, status = 404) => reply({ detail }, status);

async function readJson<T>(url: string, cache: RequestCache = "no-cache"): Promise<T> {
  const r = await fetch(url, { cache });
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return (await r.json()) as T;
}

/** Keep one copy of each file read (a failed one is tried again next time). */
const kept = new Map<string, Promise<unknown>>();
function once<T>(key: string, get: () => Promise<T>): Promise<T> {
  let p = kept.get(key) as Promise<T> | undefined;
  if (!p) {
    p = get();
    kept.set(key, p);
    p.catch(() => kept.delete(key));
  }
  return p;
}

/** The song list: songs.php looks in the folder; servers without PHP use the list the app wrote. */
async function summaries(): Promise<Summary[]> {
  let list: Summary[];
  try {
    list = await readJson<Summary[]>("songs.php", "no-store");
    if (!Array.isArray(list)) throw new Error("not a list");
  } catch {
    list = await readJson<Summary[]>("songs/songs.json", "no-store");
  }
  return list.sort((a, b) => a.title.localeCompare(b.title));
}

const songFile = (slug: string) => once(`song ${slug}`, () => readJson<SongFile>(`${folder(slug)}/song.json`));

/** Files that would be big are gzipped inside JSON (web_export._write_packed). */
async function unpack<T>(url: string): Promise<T> {
  const { gz } = await readJson<{ gz: string }>(url);
  const bytes = Uint8Array.from(atob(gz), (c) => c.charCodeAt(0));
  return (await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).json()) as T;
}
const pack = (slug: string, track: string) => once(`pack ${slug} ${track}`, () => unpack<Pack>(`${folder(slug)}/scores/${enc(track)}.json`));

// --- remembered in this browser ------------------------------------------------------------
function local<T>(key: string, fallback: T): T {
  try {
    return JSON.parse(localStorage.getItem(`cbl-stems-web.${key}`) ?? "null") ?? fallback;
  } catch {
    return fallback;
  }
}
function keep(key: string, value: unknown) {
  try {
    localStorage.setItem(`cbl-stems-web.${key}`, JSON.stringify(value));
  } catch {
    /* not remembered */
  }
}
const SETTINGS = { keep_tone: true, drums_keep_pitch: true };
const settings = () => ({ device: "", library: "", welcome_done: true, app_window: false, ...SETTINGS, ...local("settings", {}), hq_pitch: false });

type Changes = { exported: string; project: Partial<Project> };
/** What this person changed in a song; a new export starts afresh (its key may be new). */
function changes(slug: string, exported: string): Partial<Project> {
  const c = local<Changes | null>(`song.${slug}`, null);
  return c?.exported === exported ? c.project : {};
}

const plain = (s: string) =>
  s
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();

function find(list: Summary[], query: string) {
  const terms = plain(query).split(" ").filter(Boolean);
  if (!terms.length) return [];
  return list.flatMap((s) => {
    const title = plain(s.title);
    const lines = s.lyrics.map(plain);
    const all = [title, ...lines].join(" ");
    if (!terms.every((t) => all.includes(t))) return [];
    const in_title = terms.every((t) => title.includes(t));
    const score = (l: string) => terms.filter((t) => l.includes(t)).length;
    const best = lines.reduce((b, l, i) => (score(l) > score(lines[b]) ? i : b), 0);
    return [{ slug: s.slug, in_title, line: !in_title && lines.length ? s.lyrics[best] : null }];
  });
}

function listed(s: Summary): Song {
  const mine = changes(s.slug, s.exported).ui;
  return {
    slug: s.slug,
    title: s.title,
    source_file: null,
    duration: s.duration,
    runs: [{ name: "web", stems: Array(s.stems).fill("") } as unknown as Run],
    run: "web",
    analysis: { bpm: s.bpm, steady: s.steady, time_signature: s.time_signature, key: s.key },
    transpose: mine?.transpose ?? s.transpose,
    speed: mine?.speed ?? 1,
    has_lyrics: s.lyrics.length > 0,
  };
}

const named = (body: BodyInit, type: string, name: string) => new Response(body, { headers: { "Content-Type": type, "X-Name": enc(name) } });

/** Where a track's MP3 is, and how long the audio in it should be (see Player.load). */
export function webAudio(slug: string, track: string) {
  return songFile(slug).then((f) => ({ url: `${folder(slug)}/audio/${enc(track)}.mp3?v=${f.exported}`, samples: f.samples[track] }));
}

export async function webRequest(address: string, init?: RequestInit): Promise<Response> {
  const url = new URL(address, "http://web");
  const path = url.pathname.split("/").slice(2).map(decodeURIComponent); // without "" and "api"
  const q = url.searchParams;
  const method = init?.method ?? "GET";
  const body = init?.body ? JSON.parse(String(init.body)) : {};
  try {
    if (path[0] === "info")
      return reply({ version: __VERSION__, packaged: false, restart_needed: false, devices: [], models: [], settings: settings() });
    if (path[0] === "settings") {
      if (method === "PUT") keep("settings", { ...local("settings", {}), ...body });
      return reply(settings());
    }
    if (path[0] === "search") return reply(find(await summaries(), q.get("q") ?? ""));
    if (path[0] !== "songs") return refuse("The web version can't do that.");
    if (path.length === 1) return reply((await summaries()).map(listed));

    const [, slug, what, track] = path;
    const file = await songFile(slug);
    const { song } = file;
    if (what === "project") {
      keep(`song.${slug}`, { exported: file.exported, project: { ...changes(slug, file.exported), ...body } });
      return reply({});
    }
    if (what === undefined) {
      const mine = changes(slug, file.exported);
      const given = song.project;
      return reply({
        ...song,
        source_file: null,
        transpose: 0,
        speed: 1,
        project: {
          ...given,
          mixer: { ...given.mixer, ...mine.mixer, split: given.mixer.split },
          ui: { ...given.ui, ...mine.ui, metre: given.ui?.metre ?? null },
        },
      });
    }
    if (what === "cifra") return reply({ ...file.cifra, has_words: false, pasted_text: "", heard_text: "", model_installed: true });
    if (what === "cifra.txt" || what === "cifra.html") {
      const charts = await once(`charts ${slug}`, () => unpack<Record<string, { text: string; html: string }>>(`${folder(slug)}/charts.json`));
      const c = charts[`${q.get("transpose") ?? 0}|${q.get("capo") ?? 0}`];
      return what === "cifra.txt" ? named(c.text, "text/plain; charset=utf-8", song.title) : named(c.html, "text/html; charset=utf-8", song.title);
    }
    if (what === "notes" && !track) {
      const { engines, pitched, names } = file.notes;
      return reply({
        available: Object.keys(engines),
        pitched,
        engines: Object.fromEntries(Object.entries(engines).map(([s, e]) => [s, [e]])),
        chosen: engines,
        defaults: {},
        catalogue: Object.entries(names).map(([id, name]) => ({ id, name, stems: null, about: "", size_mb: 0, ready: true })),
      });
    }
    const shift = Number(q.get("transpose") ?? 0);
    const suffix = shift ? ` (${shift > 0 ? "+" : ""}${shift} st)` : "";
    if (what === "notes" && track.endsWith(".mid")) {
      const name = track.slice(0, -4);
      const midi = Uint8Array.from(atob((await pack(slug, name)).midi[shift]), (c) => c.charCodeAt(0));
      return named(midi, "audio/midi", `${song.title} - ${name.replace(/-/g, " ")}${suffix}.mid`);
    }
    if (what === "notes") return reply(await once(`notes ${slug} ${track}`, () => readJson(`${folder(slug)}/notes/${enc(track)}.json`)));
    if (what === "score") {
      const name = track.replace(/\.musicxml$/, "");
      if (!file.notes.engines[name]) return refuse(`This song came without notes for the ${name.replace(/-/g, " ")}, so there's no score.`);
      const s = (await pack(slug, name)).scores?.[`${q.get("simplify") ?? 1}|${shift}`];
      if (!s) return refuse("There's no score for this one.");
      if (s.error) return refuse(s.error);
      return name === track ? reply(s) : named(s.musicxml, "application/vnd.recordare.musicxml+xml", `${song.title} - ${name.replace(/-/g, " ")}${suffix}.musicxml`);
    }
    return refuse("The web version can't do that.");
  } catch (e) {
    console.error(e);
    return refuse("This couldn't be loaded. Check the internet connection and reload the page.");
  }
}
