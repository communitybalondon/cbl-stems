import { useSyncExternalStore } from "react";

// Light or dark, for the whole app. The colours are in styles.css (:root[data-theme=...]);
// index.html sets the attribute before the first paint. Picked with the sun / moon in the header
// and remembered in this browser; until then it's what the computer uses.
export type Theme = "light" | "dark";
const KEY = "cbl-stems.theme";
const listeners = new Set<() => void>();

export const currentTheme = (): Theme => (document.documentElement.dataset.theme === "light" ? "light" : "dark");

/** A colour of the theme in use, for things drawn on a canvas: cssColour("--lane"). */
export function cssColour(name: string): string {
  const key = currentTheme() + name; // looked up once per theme: drawings ask for them on every frame
  let c = found.get(key);
  if (!c) found.set(key, (c = getComputedStyle(document.documentElement).getPropertyValue(name).trim()));
  return c;
}
const found = new Map<string, string>();

function tintWindow() {
  // the title bar of the app's own window (Chrome, Edge)
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", cssColour("--g"));
}

export function setTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* not remembered */
  }
  tintWindow();
  listeners.forEach((f) => f());
}

/** The theme in use; the component is drawn again when it changes. */
export function useTheme(): Theme {
  return useSyncExternalStore((f) => {
    listeners.add(f);
    return () => listeners.delete(f);
  }, currentTheme);
}

tintWindow();
