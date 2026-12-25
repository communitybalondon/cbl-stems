import type { ReactNode } from "react";
import type { EngineInfo } from "./api";
import { ThemeIcon } from "./Icons";
import { quitApp } from "./lifecycle";
import { WEB } from "./request";
import { setTheme, useTheme } from "./theme";

export function ThemeButton() {
  const dark = useTheme() === "dark";
  const tip = dark ? "Switch to light" : "Switch to dark";
  return (
    <button className="theme-btn" aria-label={tip} title={tip} onClick={() => setTheme(dark ? "light" : "dark")}>
      <ThemeIcon name={dark ? "sun" : "moon"} />
    </button>
  );
}

/** The bar at the top of every page: what's open on the left, the same buttons always on the right. */
export default function Header({
  title,
  titleTip,
  library = true,
  models = true,
  tabs,
  actions,
  more,
  end,
  info,
}: {
  title: ReactNode;
  titleTip?: string;
  library?: boolean; // the Library button (every page but the library itself)
  models?: boolean;
  tabs?: ReactNode;
  actions?: ReactNode; // before Models
  more?: ReactNode; // between Models and Quit
  end?: ReactNode; // after Quit
  info: EngineInfo | null;
}) {
  return (
    <header className="bar">
      <div className="bar-left">
        {library && (
          <a className="button" href="#/" title="Back to the library">
            Library
          </a>
        )}
        <h1 title={titleTip}>{title}</h1>
      </div>
      {tabs}
      <div className="bar-right">
        <ThemeButton />
        {actions}
        {models && !WEB && (
          <a className="button" href="#/models" title="Separation models, note engines and settings">
            Models
          </a>
        )}
        {more}
        {info?.packaged && (
          <button className="quit" onClick={() => quitApp()} title="Stop CBL Stems (closing its window does too)">
            Quit
          </button>
        )}
        {end}
      </div>
    </header>
  );
}
