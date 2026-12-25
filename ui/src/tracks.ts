// Stems that are split further (src/cbl_stems/split.py): names, and what plays when a group is
// shown split. The rules here are the same as in library.py and export.py, so exports match.
import { type Mixer, type Run } from "./api";

export type Group = "guitar" | "keys";

export const GROUPS: Record<Group, { name: string; of: string[]; models: string[] }> = {
  guitar: { name: "guitar", of: ["guitar"], models: ["electric-guitar", "acoustic-guitar"] },
  keys: { name: "keys", of: ["piano", "other"], models: ["piano", "organ", "synth", "digital-piano"] },
};

const PARTS: Record<string, { group: Group; name: string; full: string; kind: string }> = {
  "electric-guitar": { group: "guitar", name: "Electric", full: "electric guitar", kind: "guitar" },
  "acoustic-guitar": { group: "guitar", name: "Acoustic", full: "acoustic guitar", kind: "guitar" },
  "keys-piano": { group: "keys", name: "Piano", full: "piano", kind: "piano" },
  "keys-electric-piano": { group: "keys", name: "Electric piano", full: "electric piano", kind: "piano" },
  "keys-organ": { group: "keys", name: "Organ", full: "organ", kind: "other" },
  "keys-synth": { group: "keys", name: "Synth", full: "synth", kind: "other" },
  "keys-rest": { group: "keys", name: "Rest", full: "rest of the keys", kind: "other" },
};

/** The group a part belongs to (null for a plain stem). */
export const groupOf = (track: string): Group | null => PARTS[track]?.group ?? null;
/** The kind of stem a part is, for notes and scores ("electric-guitar" is a guitar). */
export const kindOf = (track: string): string => PARTS[track]?.kind ?? track;
/** Under its group: "Electric". */
export const shortName = (track: string): string => PARTS[track]?.name ?? track;
/** On its own: "electric guitar". */
export const fullName = (track: string): string => PARTS[track]?.full ?? track;

/** The groups shown split in the mixer (and really split in this separation). */
export function shownGroups(run: Run, mixer: Mixer): Group[] {
  return (Object.keys(GROUPS) as Group[]).filter((g) => mixer.split?.includes(g) && run.splits?.[g]);
}

/** One line of the mixer: a stem, a group's own line, or one of its parts. */
export type Row = { track: string; type: "stem" | "group" | "part" };

export function mixerRows(run: Run, mixer: Mixer): Row[] {
  const shown = shownGroups(run, mixer);
  const rows: Row[] = [];
  const seen = new Set<string>();
  for (const stem of run.stems) {
    const g = shown.find((x) => run.splits[x]!.of.includes(stem));
    if (!g) rows.push({ track: stem, type: "stem" });
    else if (!seen.has(g)) {
      seen.add(g);
      rows.push({ track: g, type: "group" }, ...run.splits[g]!.parts.map((p): Row => ({ track: p, type: "part" })));
    }
  }
  return rows;
}

const SHOWN_ORDER = ["vocals", "guitar", "keys", "piano", "other", "bass", "drums"];

/** The mixer's lines in the order they're shown (runs list their stems in their model's order). */
export function shownRows(run: Run, mixer: Mixer): Row[] {
  const place = (r: Row) => {
    const i = SHOWN_ORDER.indexOf(groupOf(r.track) ?? r.track);
    return i < 0 ? SHOWN_ORDER.length : i;
  };
  return mixerRows(run, mixer)
    .map((r, i) => ({ r, i, at: place(r) }))
    .sort((a, b) => a.at - b.at || a.i - b.i)
    .map((x) => x.r);
}

/** The tracks that play: the stems, with a split group's parts in its place. */
export const playingTracks = (run: Run, mixer: Mixer): string[] =>
  mixerRows(run, mixer)
    .filter((r) => r.type !== "group")
    .map((r) => r.track);

/** Which tracks are heard: a group's solo plays its parts that aren't muted; its mute covers them all. */
export function audibleTracks(tracks: string[], mixer: Mixer): Set<string> {
  const on = (name: string | null, what: "mute" | "solo") => !!name && !!mixer.stems[name]?.[what];
  const soloed = tracks.some((t) => on(t, "solo") || on(groupOf(t), "solo"));
  return new Set(
    tracks.filter((t) =>
      soloed ? on(t, "solo") || (on(groupOf(t), "solo") && !on(t, "mute")) : !on(t, "mute") && !on(groupOf(t), "mute"),
    ),
  );
}

/** How much to turn a track's file back up (files are turned down when written, if they would clip). */
export function undoDb(run: Run, track: string): number {
  const g = groupOf(track);
  return -(run.gain_db + ((g && run.splits?.[g]?.gain_db) || 0));
}
