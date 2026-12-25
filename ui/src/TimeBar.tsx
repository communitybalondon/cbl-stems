import type { ReactNode } from "react";
import { AcrossIcon, UpDownIcon } from "./Icons";
import type { GridLines } from "./Waveform";

export type Zoom = { value: number; set: (x: number) => void; less: () => void; more: () => void }; // value 0..1

/** The row of view tools over the tracks and over the piano roll: grid, what's on screen, zoom both ways. */
export default function TimeBar({
  lines,
  setLines,
  hasBeats,
  showing,
  children,
  across,
  tall,
  onFit,
  drawZoom,
}: {
  lines: GridLines;
  setLines: (l: GridLines) => void;
  hasBeats: boolean;
  showing: string;
  children?: ReactNode; // in the middle
  across: Zoom;
  tall: Zoom;
  onFit: () => void;
  drawZoom?: { on: boolean; toggle: () => void }; // zoom by drawing a box (the piano roll)
}) {
  const slider = (z: Zoom, label: string, icon: ReactNode, tip: string) => (
    <div className="zoomer" role="group" aria-label={label} title={tip}>
      {icon}
      <button className="sq" onClick={z.less} disabled={z.value <= 0} aria-label={`${label}: less`}>
        −
      </button>
      <input type="range" min={0} max={1} step={0.005} value={z.value} onChange={(e) => z.set(Number(e.target.value))} aria-label={label} />
      <button className="sq" onClick={z.more} disabled={z.value >= 1} aria-label={`${label}: more`}>
        +
      </button>
    </div>
  );
  return (
    <div className="tools timebar" role="toolbar" aria-label="View">
      <label title="Lines over the tracks and the piano roll">
        Grid
        <select value={hasBeats ? lines : "off"} disabled={!hasBeats} onChange={(e) => setLines(e.target.value as GridLines)}>
          <option value="off">Off</option>
          <option value="bars">Bars</option>
          <option value="beats">Beats</option>
        </select>
      </label>
      <span className="showing">{showing}</span>
      <div className="fill">{children}</div>
      {slider(across, "Zoom across", <AcrossIcon />, "Zoom across (+ and − keys; pinch, or Cmd / Ctrl + scroll)")}
      {slider(tall, "Zoom up and down", <UpDownIcon />, "Taller or shorter (Option / Alt + scroll)")}
      {drawZoom && (
        <button className={drawZoom.on ? "on" : ""} aria-pressed={drawZoom.on} onClick={drawZoom.toggle} title="Then draw a box on the piano roll to zoom into it (Esc to cancel)">
          Zoom window
        </button>
      )}
      <button onClick={onFit} title="The whole song, and everything in height (0)">
        Fit
      </button>
    </div>
  );
}
