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
