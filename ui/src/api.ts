import { request } from "./request";
import { currentTheme } from "./theme";
// Talking to the local engine (src/cbl_stems/server.py).

export type ModelInfo = {
  id: string;
  name: string;
  stems: string[];
  installed: boolean;
  size_mb: number | null;
  license: string;
  architecture: string;
  can_download: boolean;
};

/** One model on the Models screen. */
export type ModelStatus = {
  id: string;
  name: string;
  architecture: string;
  stems: string[];
  size_mb: number | null;
  license: string;
  notes: string;
  source: "builtin" | "local";
  builtin: boolean;
  installed: boolean;
  default: boolean;
  trusted_pickle: boolean;
  can_download: boolean;
  disk_mb: number;
  partial_mb: number;
  folder: string;
  files: string[];
};

export type Architecture = { id: string; tested: boolean; common: boolean; missing_package: string | null };
export type ModelList = { default: string | null; models: ModelStatus[]; architectures: Architecture[]; models_folder: string };
export type VerifyResult = { ok: boolean; files: { file: string; ok: boolean; missing?: boolean; actual?: string; expected?: string }[] };
/** What the engine made of an uploaded / linked model file. */
export type UploadedFile = {
  token: string;
  kind: "config" | "checkpoint";
  file: string;
  size_mb?: number;
  architecture?: string | null; // config only: the guessed model type
  stems?: string[];
  url?: string;
};
export type Settings = {
  device: string;
  library: string;
  welcome_done: boolean;
  app_window: boolean;
  keep_tone: boolean; // player: formant compensation on key changes
  drums_keep_pitch: boolean; // player: key changes leave the drums alone
  hq_pitch: boolean; // key changes also rendered in high quality (Rubber Band) by the engine
};

export type PitchedStatus = { ready: boolean; tag: string; stems: string[]; job: number | null };

export type EngineInfo = {
  version: string;
  torch: string;
  platform: string;
  devices: { id: string; name: string }[];
  auto_device: string;
  default_model: string | null;
  models: ModelInfo[];
  device_setting: string; // Models > Settings: the device for separations
  settings: Settings;
  packaged: boolean; // started by the Mac app / Windows launcher (Quit button, Welcome page, songs folder)
  data_folder: string; // where songs live (the library is data_folder/library)
  models_folder: string;
  logs_folder: string;
  library: string;
  beat_model_installed: boolean;
  restart_needed: boolean; // the app's files changed since the engine started
};

export type Run = {
  name: string;
  model_id: string;
  model_name: string;
  excerpt: boolean;
  start: number; // where an excerpt starts in the song (the beat grid is for the whole song)
  stems: string[];
  sample_rate: number;
  gain_db: number;
  audio_seconds: number | null;
  device_name: string;
  separate_seconds: number | null;
  residual_db: number | null;
  finished_at: string;
  splits: Partial<Record<"guitar" | "keys", SplitInfo>>; // stems split further (split.py)
  heard: Partial<Record<"guitar" | "keys", string[]>>; // the split models already run
};

/** How a group was split further. */
export type SplitInfo = {
  of: string[]; // the stems it was made from
  parts: string[];
  folded: string[]; // parts with almost nothing in them, added to the rest
  looked_for: string[];
  gain_db: number;
  finished_at: string;
};

export type ChordSegment = { start: number; end: number; chord: string; root: string | null; bass: string | null };

export type Analysis = {
  duration: number;
  device: string;
  beats: number[];
  downbeats: number[];
  beat_numbers: number[];
  tempo: {
    bpm: number;
    min_bpm: number;
    max_bpm: number;
    steady: boolean;
    beats_per_bar: number;
    time_signature: string;
  } | null;
  key: { name: string; confidence: number; alternative: string; source: string };
  chords?: ChordSet;
  chord_engine?: string; // which finder's chords are used ("jiang", "btc", "v1")
  chord_sets?: Record<string, ChordSet>; // every finder's chords
  metre?: string; // the most likely time signature
  metres?: Record<string, Metre>; // every reading that makes sense (3/4 or 6/8, 4/4 or 12/8)
};

export type ChordSet = { segments: ChordSegment[]; source: string; method?: string; engine?: string; seconds?: number };

/** The chord finders, in the order they're offered. */
export const CHORD_ENGINES: [string, string][] = [
  ["v1", "Original"],
  ["v1notes", "Original + notes"],
  ["jiang", "Jiang"],
  ["btc", "BTC"],
];

export type Metre = {
  label: string;
  note: string;
  beats: number[];
  downbeats: number[];
  beat_numbers: number[];
  tempo: NonNullable<Analysis["tempo"]>;
};

export type AnalysisSummary = { bpm: number | null; steady: boolean | null; time_signature: string | null; key: string | null };

/** Saved per song: loop, snap, speed, click. */
export type PracticeSettings = {
  loop: { start: number; end: number } | null;
  loop_on: boolean;
  snap: "bar" | "beat" | "off";
  speed: number; // 1 = 100%
  click_on: boolean;
  click_db: number;
  metre: string | null; // the time signature chosen by hand (null = the detected one)
  transpose: number; // key change in semitones
  capo: number; // for the cifra's chord shapes
};

export function defaultPractice(): PracticeSettings {
  return { loop: null, loop_on: false, snap: "bar", speed: 1, click_on: false, click_db: -6, metre: null, transpose: 0, capo: 0 };
}

export type StemSettings = { volume_db: number; pan: number; mute: boolean; solo: boolean };
/** split: the groups shown as their parts ("guitar", "keys"). A group's own fader is in stems too. */
export type Mixer = { master_db: number; stems: Record<string, StemSettings>; split?: string[] };

export type Project = {
  title?: string;
  run?: string;
  mixer?: Mixer;
  ui?: Partial<PracticeSettings>;
  source?: { file: string; original_name: string; duration: number | null; imported_at: string };
};

export type Song = {
  slug: string;
  title: string;
  source_file: string | null;
  duration: number | null;
  runs: Run[];
  run: string | null;
  analysis: AnalysisSummary | null;
  transpose: number; // key change last used in the player (semitones)
  speed: number; // speed last used in the player (1 = 100%)
  has_lyrics: boolean;
  project?: Project;
  analysis_full?: Analysis | null;
};

/** A library search hit: in the title, or the lyrics line that matched. */
export type SearchHit = { slug: string; in_title: boolean; line: string | null };

export type Job = {
  id: number;
  slug: string;
  title: string;
  model_id: string | null;
  kind: "separate" | "analyse" | "chords" | "pitch" | "lyrics" | "notes" | "split" | "web" | "download" | "add_model";
  device: string;
  stems: string[] | null;
  state: "queued" | "running" | "done" | "failed" | "cancelled";
  progress: number;
  message: string;
  device_name: string;
  error: string;
  run: string;
  eta_seconds: number | null;
  elapsed_seconds: number | null;
  finished_at: number | null;
};

/** A note engine, and which notes a song has. */
export type NoteEngine = { id: string; name: string; stems: string[] | null; about: string; size_mb: number; ready: boolean };
export type NotesMeta = {
  available: string[];
  pitched: string[];
  engines: Record<string, string[]>; // stem -> engines that have notes for it
  chosen: Record<string, string>; // stem -> engine shown
  defaults?: Record<string, string>; // stem -> what "Find notes" uses
  at_once?: string[]; // already found while finding the chords
  catalogue: NoteEngine[];
};

/** What a web package of a song would hold (web_export.check). */
export type WebCheck = { tracks: string[]; notes: string[]; no_notes: string[]; analysed: boolean; lyrics: boolean; folder: string; name: string }; // name: its folder on the website

export type ExportResult = { folder: string; files: string[]; download: string; gain_db: number; note: string };

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await request(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

const enc = encodeURIComponent;

/** Note engines that need Hugging Face access (MuScriptor): Models > Note engines. */
export type GatedEngine = { id: string; name: string; size_mb: number; ready: boolean; from_file: boolean; page: string };
export type GatedEngines = { engines: GatedEngine[]; conditions: string[]; signed_in: boolean };

/** The packaged app's updates (src/cbl_stems/updates.py). */
export type UpdateStatus = {
  enabled: boolean;
  why_not: string;
  current: string;
  checking: boolean;
  checked_at: number | null;
  error: string;
  available: boolean;
  latest: string | null;
  notes: string;
  date: string;
  needs_installer: boolean; // this update needs the new installer (a newer launcher)
  installer_url: string;
  releases_page: string;
  download: { state: "idle" | "downloading" | "ready" | "failed"; done: number; total: number; error: string };
  failed: { version: string; error: string } | null; // an update that didn't install at the last restart
  just_updated: { version: string; notes: string; date: string } | null; // installed as an update, not read yet
};

export const api = {
  info: () => call<EngineInfo>("GET", "/api/info"),
  songs: () => call<Song[]>("GET", "/api/songs"),
  song: (slug: string) => call<Song>("GET", `/api/songs/${enc(slug)}`),
  search: (q: string) => call<SearchHit[]>("GET", `/api/search?q=${encodeURIComponent(q)}`),
  saveProject: (slug: string, changes: Partial<Project>) =>
    call<Project>("PUT", `/api/songs/${enc(slug)}/project`, changes),
  removeSong: (slug: string) => call<{ moved_to: string }>("DELETE", `/api/songs/${enc(slug)}`),
  models: () => call<ModelList>("GET", "/api/models"),
  downloadModel: (id: string) => call<{ job: number }>("POST", `/api/models/${enc(id)}/download`),
  verifyModel: (id: string) => call<VerifyResult>("POST", `/api/models/${enc(id)}/verify`),
  deleteModel: (id: string) => call<{ freed_mb: number; removed_from_list: boolean }>("DELETE", `/api/models/${enc(id)}`),
  setDefaultModel: (model_id: string) => call<ModelList>("PUT", "/api/models/default", { model_id }),
  configFromLink: (url: string, token: string | null) =>
    call<UploadedFile>("POST", "/api/models/config-link", { url, token }),
  addModel: (body: object) => call<{ job: number }>("POST", "/api/models", body),
  discardUpload: (token: string) => call<{ ok: boolean }>("DELETE", `/api/models/upload/${enc(token)}`),
  settings: () => call<Settings>("GET", "/api/settings"),
  updateStatus: () => call<UpdateStatus>("GET", "/api/update"),
  checkForUpdate: () => call<UpdateStatus>("POST", "/api/update/check"),
  installUpdate: () => call<UpdateStatus>("POST", "/api/update/install"),
  updateSeen: () => call<UpdateStatus>("POST", "/api/update/seen"),
  forgetFailedUpdate: () => call<UpdateStatus>("POST", "/api/update/forget-failed"),
  quit: (restart = false) => call<{ ok: boolean }>("POST", "/api/quit", { restart }),
  claimPage: (page: string) => call<{ ok: boolean }>("POST", "/api/pages/claim", { page }),
  saveSettings: (changes: Partial<Settings>) => call<Settings>("PUT", "/api/settings", changes),
  separate: (slugs: string[], model_id: string, device: string | null, stems: string[] | null, find_notes = false) =>
    call<{ added: number[] }>("POST", "/api/jobs", { slugs, model_id, device, stems, find_notes }),
  notes: (slug: string) => call<NotesMeta>("GET", `/api/songs/${enc(slug)}/notes`),
  findNotes: (slug: string, stems: string[]) => call<{ added: number[] }>("POST", "/api/jobs", { slugs: [slug], kind: "notes", stems }),
  analyse: (slugs: string[]) => call<{ added: number[] }>("POST", "/api/jobs", { slugs, kind: "analyse" }),
  splitModels: () => call<{ installed: string[]; size_mb: number }>("GET", "/api/split-models"),
  split: (slug: string, run: string, group: string, look_for: string[] | null) =>
    call<{ added: number[] }>("POST", "/api/jobs", { slugs: [slug], kind: "split", run, stems: [group], look_for }),
  pitched: (slug: string, run: string, semitones: number, formant: boolean, skip: string[], tracks: string[]) =>
    call<PitchedStatus>("POST", `/api/songs/${encodeURIComponent(slug)}/runs/${encodeURIComponent(run)}/pitched`, {
      semitones,
      formant,
      skip,
      tracks,
    }),
  pitchedUrl: (slug: string, run: string, tag: string, stem: string) =>
    `/api/songs/${encodeURIComponent(slug)}/runs/${encodeURIComponent(run)}/pitched/${tag}/${encodeURIComponent(stem)}.flac`,
  findChords: (slug: string) => call<{ added: number[] }>("POST", "/api/jobs", { slugs: [slug], kind: "chords" }),
  chooseChords: (slug: string, engine: string) => call<{ analysis: Analysis }>("PUT", `/api/songs/${encodeURIComponent(slug)}/chords`, { engine }),
  pasteLyrics: (slug: string, text: string) =>
    call<{ needs_transcription: boolean }>("POST", `/api/songs/${enc(slug)}/lyrics`, { text }),
  cancelJob: (id: number) => call<{ cancelled: boolean }>("DELETE", `/api/jobs/${id}`),
  export: (slug: string, body: object) => call<ExportResult>("POST", `/api/songs/${enc(slug)}/export`, body),
  webCheck: (slug: string, run: string, mixer: Mixer) => call<WebCheck>("POST", `/api/songs/${enc(slug)}/web/check`, { run, mixer }),
  webExport: (slug: string, body: { run: string; mixer: Mixer; transpose: number; capo: number; metre: string | null }) =>
    call<{ job: number }>("POST", `/api/songs/${enc(slug)}/web`, body),
  webReveal: () => call<{ ok: boolean }>("POST", "/api/web/reveal"),
  reveal: (slug: string, file: string) => call<{ ok: boolean }>("POST", `/api/songs/${enc(slug)}/reveal`, { file }),
  stemUrl: (slug: string, run: string, stem: string, ext: "flac" | "wav" = "flac") =>
    `/api/songs/${enc(slug)}/runs/${enc(run)}/${enc(stem)}.${ext}`,
  exportUrl: (slug: string, file: string) => `/api/songs/${enc(slug)}/exports/${enc(file)}`,

  // Upload one file, reporting progress (fetch can't report upload progress, XHR can).
  importFile(file: File, onProgress: (frac: number) => void): Promise<Song> {
    return upload<Song>("/api/songs", file, onProgress);
  },
  noteEngines: () => call<GatedEngines>("GET", "/api/note-engines"),
  addNoteEngineFile(file: File, onProgress: (frac: number) => void): Promise<{ added: string; engines: GatedEngine[] }> {
    return upload(`/api/note-engines/file?accepted=true`, file, onProgress);
  },
  saveHfToken: (token: string) =>
    call<{ signed_in: boolean; user: string; access: Record<string, boolean> }>("POST", "/api/hf-token", { token }),
  uploadModelFile(file: File, token: string | null, onProgress: (frac: number) => void): Promise<UploadedFile> {
    return upload<UploadedFile>(`/api/models/upload${token ? `?token=${enc(token)}` : ""}`, file, onProgress);
  },
};

function upload<T>(url: string, file: File, onProgress: (frac: number) => void): Promise<T> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText));
        else {
          let msg = xhr.statusText;
          try {
            msg = JSON.parse(xhr.responseText).detail ?? msg;
          } catch {
            /* not JSON */
          }
          reject(new Error(msg));
        }
      };
      xhr.onerror = () => reject(new Error("Couldn't reach the engine. Is `cbl-stems app` still running?"));
      const form = new FormData();
      form.append("file", file);
      xhr.send(form);
    });
}

// --- small helpers used across screens -----------------------------------
export function formatTime(seconds: number | null | undefined, tenths = false): string {
  if (seconds == null || !isFinite(seconds)) return "–";
  const s = Math.max(0, seconds);
  const m = Math.floor(s / 60);
  const rest = s - m * 60;
  const sec = tenths ? rest.toFixed(1).padStart(4, "0") : String(Math.floor(rest)).padStart(2, "0");
  return `${m}:${sec}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds - m * 60);
  return `${m} min ${String(s).padStart(2, "0")} s`;
}

// A stem's colour in the light and in the dark theme.
const STEM_COLOURS: Record<string, [string, string]> = {
  vocals: ["#efb340", "#f3d13f"],
  guitar: ["#7cae48", "#58d183"],
  piano: ["#e27f9f", "#e98ad6"],
  bass: ["#6aa9dc", "#5aabff"],
  drums: ["#e58468", "#ff8160"],
  other: ["#a98fd6", "#a99bff"],
  "electric-guitar": ["#94c063", "#7fe0a2"],
  "acoustic-guitar": ["#bccb55", "#3cc9c6"],
  keys: ["#c987bd", "#c993ea"],
  "keys-piano": ["#eb9bb5", "#f2aee4"],
  "keys-electric-piano": ["#d4a0b4", "#c98fd0"],
  "keys-organ": ["#bba6e0", "#bdb2ff"],
  "keys-synth": ["#9fa3dc", "#8f9dff"],
  "keys-rest": ["#c3b3d9", "#cfc4f5"],
};

export function stemColour(stem: string): string {
  const [light, dark] = STEM_COLOURS[stem] ?? ["#9aa7ad", "#b7c4ca"];
  return currentTheme() === "light" ? light : dark;
}

export function defaultStemSettings(): StemSettings {
  return { volume_db: 0, pan: 0, mute: false, solo: false };
}
