import { useCallback, useState } from "react";

// Song page sections that fold up (Stems, Piano roll, Score, Cifra): open or closed, remembered
// in this browser so each song opens the way you left it.
const KEY = "cbl-stems.panels";

function load(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}");
  } catch {
    return {};
  }
}

export function usePanel(name: string, initial = true): [boolean, () => void, (open: boolean) => void] {
  const [open, setOpen] = useState<boolean>(() => load()[name] ?? initial);
  const set = useCallback(
    (next: boolean) => {
      setOpen(next);
      try {
        localStorage.setItem(KEY, JSON.stringify({ ...load(), [name]: next }));
      } catch {
        /* not remembered */
      }
    },
    [name],
  );
  const toggle = useCallback(() => setOpen((o) => {
    try {
      localStorage.setItem(KEY, JSON.stringify({ ...load(), [name]: !o }));
    } catch {
      /* not remembered */
    }
    return !o;
  }), [name]);
  return [open, toggle, set];
}
