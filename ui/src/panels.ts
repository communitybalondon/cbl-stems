import { useCallback, useState } from "react";

// How the song page was left (the tab, the practice panel, the grid, track heights), remembered
// in this browser so each song opens the same way.
const KEY = "cbl-stems.view";

function load(): Record<string, unknown> {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}");
  } catch {
    return {};
  }
}

export function useSaved<T>(name: string, initial: T): [T, (next: T) => void] {
  const [value, setValue] = useState<T>(() => (load()[name] as T | undefined) ?? initial);
  const set = useCallback(
    (next: T) => {
      setValue(next);
      try {
        localStorage.setItem(KEY, JSON.stringify({ ...load(), [name]: next }));
      } catch {
        /* not remembered */
      }
    },
    [name],
  );
  return [value, set];
}
