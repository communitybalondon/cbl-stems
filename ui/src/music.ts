// Note names, keys and chord transposition (for the key-change feature).

const SHARPS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const FLATS = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
const PC: Record<string, number> = {
  C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, Fb: 4, "E#": 5, F: 5, "F#": 6, Gb: 6, G: 7,
  "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11, Cb: 11, "B#": 0,
};
// Keys written with flats (the rest use sharps).
const FLAT_KEYS = new Set(["F major", "Bb major", "Eb major", "Ab major", "Db major", "Gb major",
  "D minor", "G minor", "C minor", "F minor", "Bb minor", "Eb minor"]);
// How each key is usually named (e.g. Db major rather than C# major, F# major rather than Gb).
const MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"];

const mod12 = (n: number) => ((n % 12) + 12) % 12;

/** "G major" + 2 -> "A major". */
export function transposeKey(key: string, semitones: number): string {
  const [tonic, mode] = key.split(" ");
  if (!(tonic in PC) || semitones === 0) return key;
  const pc = mod12(PC[tonic] + semitones);
  return `${(mode === "minor" ? MINOR_NAMES : MAJOR_NAMES)[pc]} ${mode}`;
}

export function usesFlats(key: string | null | undefined): boolean {
  return !!key && FLAT_KEYS.has(key);
}

/** Move one note name, spelled for the target key. */
export function transposeNote(note: string, semitones: number, flats: boolean): string {
  if (!(note in PC)) return note;
  return (flats ? FLATS : SHARPS)[mod12(PC[note] + semitones)];
}

/** "F#m7/C#" + 1 in a flat key -> "Gm7/D". Anything that isn't a chord is returned as it is. */
export function transposeChord(chord: string, semitones: number, flats: boolean): string {
  if (!chord || chord === "N") return chord;
  const m = chord.match(/^([A-G][#b]?)([^/]*)(?:\/([A-G][#b]?))?$/);
  if (!m) return chord;
  const [, root, quality, bass] = m;
  const out = transposeNote(root, semitones, flats) + quality;
  return bass ? `${out}/${transposeNote(bass, semitones, flats)}` : out;
}

/** "+2", "−3", "0". */
export function semitoneLabel(n: number): string {
  return n > 0 ? `+${n}` : n < 0 ? `−${Math.abs(n)}` : "0";
}

// --- naming a chord from the notes that sound (piano roll's chord inspector) --------------
const SHAPES: [string, number[]][] = [
  ["", [0, 4, 7]],
  ["m", [0, 3, 7]],
  ["5", [0, 7]],
  ["7", [0, 4, 7, 10]],
  ["maj7", [0, 4, 7, 11]],
  ["m7", [0, 3, 7, 10]],
  ["6", [0, 4, 7, 9]],
  ["m6", [0, 3, 7, 9]],
  ["sus2", [0, 2, 7]],
  ["sus4", [0, 5, 7]],
  ["7sus4", [0, 5, 7, 10]],
  ["add9", [0, 2, 4, 7]],
  ["madd9", [0, 2, 3, 7]],
  ["9", [0, 2, 4, 7, 10]],
  ["maj9", [0, 2, 4, 7, 11]],
  ["m9", [0, 2, 3, 7, 10]],
  ["dim", [0, 3, 6]],
  ["aug", [0, 4, 8]],
  ["dim7", [0, 3, 6, 9]],
  ["m7b5", [0, 3, 6, 10]],
];

export type NamedChord = { name: string; root: number; tones: string[]; extras: string[]; bass: string | null };

/**
 * The chord that best explains a set of note names. weights[pc] = how much each note name
 * sounds (0 = not at all); bassPc = the lowest note, if known. Notes outside the shape count
 * against it, missing shape notes a little (a missing 5th hardly), simpler shapes win ties,
 * and a root in the bass is preferred.
 */
export function chordFromNotes(weights: number[], bassPc: number | null, flats: boolean, bassBonus = 0.08): NamedChord | null {
  const total = weights.reduce((a, b) => a + b, 0);
  if (total <= 0) return null;
  const w = weights.map((x) => x / total);
  let best: { score: number; root: number; name: string; ivs: number[] } | null = null;
  for (let root = 0; root < 12; root++) {
    if (w[root] <= 0) continue; // the root has to be played
    for (const [name, ivs] of SHAPES) {
      const inShape = new Set(ivs.map((i) => (root + i) % 12));
      let score = 0;
      for (let pc = 0; pc < 12; pc++) score += inShape.has(pc) ? w[pc] : -0.8 * w[pc];
      for (const i of ivs) if (w[(root + i) % 12] <= 0) score -= i === 7 ? 0.02 : 0.07;
      score -= 0.012 * ivs.length;
      if (bassPc !== null && bassPc === root) score += bassBonus;
      if (!best || score > best.score + 1e-9) best = { score, root, name, ivs };
    }
  }
  if (!best) return null;
  const names = flats ? FLATS : SHARPS;
  const played = best.ivs.filter((i) => w[(best!.root + i) % 12] > 0);
  const extra = [...Array(12).keys()].filter((pc) => w[pc] > 0 && !best!.ivs.includes(mod12(pc - best!.root)));
  const tones = played.map((i) => names[(best!.root + i) % 12]);
  const extras = extra.map((pc) => names[pc]);
  const slash = bassPc !== null && bassPc !== best.root ? names[bassPc] : null;
  return { name: names[best.root] + best.name + (slash ? `/${slash}` : ""), root: best.root, tones, extras, bass: slash };
}
