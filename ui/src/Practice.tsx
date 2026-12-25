import { useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { formatTime, type PracticeSettings } from "./api";
import { CogIcon } from "./Icons";
import { WEB } from "./request";
import { semitoneLabel, transposeKey } from "./music";

export const MIN_SPEED = 0.25;
export const MAX_SPEED = 1.2;
const SPEED_STOPS = [0.25, 0.5, 0.75, 0.9, 1, 1.1, 1.2]; // where the − and + buttons stop

type PitchOptions = { keep_tone?: boolean; drums_keep_pitch?: boolean; hq_pitch?: boolean };

/** Speed, key, loop and click, beside whichever tab is open. */
export default function Practice({
  practice,
  setPractice,
  setSpeed,
  setTranspose,
  setLoopPoint,
  ready,
  hasBeats,
  keyName,
  keepTone,
  drumsKeepPitch,
  hq,
  hqNote,
  hasDrums,
  onPitchOption,
  loopBars,
  children,
}: {
  practice: PracticeSettings;
  setPractice: Dispatch<SetStateAction<PracticeSettings>>;
  setSpeed: (x: number) => void;
  setTranspose: (n: number) => void;
  setLoopPoint: (which: "start" | "end") => void;
  ready: boolean;
  hasBeats: boolean;
  keyName: string | null; // the song's own key
  keepTone: boolean;
  drumsKeepPitch: boolean;
  hq: boolean;
  hqNote: string;
  hasDrums: boolean;
  onPitchOption: (o: PitchOptions) => void;
  loopBars: string | null; // "bars 41 to 48", when the loop is on bar lines
  children?: ReactNode; // about the song
}) {
  const [menu, setMenu] = useState(false);
  const keyBox = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!menu) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !keyBox.current?.contains(e.target as Node)) setMenu(false);
    };
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", close);
    };
  }, [menu]);

  const { speed, transpose, loop } = practice;
  const slower = SPEED_STOPS.filter((s) => s < speed - 0.001).pop();
  const faster = SPEED_STOPS.find((s) => s > speed + 0.001);
  const pct = `${Math.round(speed * 100)}%`;
  const moved = transpose !== 0;

  return (
    <aside className="practice" aria-label="Practice">
      <h2>Practice</h2>

      <section aria-label="Speed">
        <div className={`line ${speed !== 1 ? "changed" : ""}`}>
          <span>Speed</span>
          <strong>{pct}</strong>
        </div>
        <div className="steps">
          <button className="sq" aria-label="Slower, next step" title="Slower: 90, 75, 50, 25%" disabled={!slower} onClick={() => slower && setSpeed(slower)}>
            −
          </button>
          <input
            type="range"
            min={MIN_SPEED * 100}
            max={MAX_SPEED * 100}
            step={1}
            value={Math.round(speed * 100)}
            aria-label="Speed"
            title="The pitch stays the same ([ and ] keys: 5% steps; double-click: 100%)"
            onChange={(e) => setSpeed(Number(e.target.value) / 100)}
            onDoubleClick={() => setSpeed(1)}
          />
          <button className="sq" aria-label="Faster, next step" title="Faster, next step" disabled={!faster} onClick={() => faster && setSpeed(faster)}>
            +
          </button>
        </div>
        <div className="under">
          <button className={`link ${speed === 1 ? "quiet" : ""}`} onClick={() => setSpeed(1)}>
            Back to 100%
          </button>
        </div>
      </section>

      <section className="key" aria-label="Key" ref={keyBox}>
        <div className={`line ${moved ? "changed" : ""}`}>
          <span>Key</span>
          <span>
            <strong>{keyName ? transposeKey(keyName, transpose) : semitoneLabel(transpose)}</strong>
            {moved && keyName && ` (${keyName})`}
          </span>
        </div>
        <div className={`steps ${moved ? "changed" : ""}`}>
          <button className="sq" aria-label="Key down" title="Half a step down (, key)" disabled={transpose <= -6} onClick={() => setTranspose(transpose - 1)}>
            −
          </button>
          <span title="Half steps from the song's own key">{semitoneLabel(transpose)}</span>
          <button className="sq" aria-label="Key up" title="Half a step up (. key)" disabled={transpose >= 6} onClick={() => setTranspose(transpose + 1)}>
            +
          </button>
          <button className="sq" aria-label="Key change options" title="Key change options" aria-expanded={menu} onClick={() => setMenu((m) => !m)}>
            <CogIcon />
          </button>
        </div>
        <div className="under">
          <button className={`link ${moved ? "" : "quiet"}`} onClick={() => setTranspose(0)}>
            Back to {keyName ?? "the original key"}
          </button>
          {hqNote && (
            <span className="muted small-text" title="High-quality key change (Rubber Band)">
              {hqNote}
            </span>
          )}
        </div>
        {menu && (
          <div className="pitch-menu" role="group" aria-label="Key change options">
            <label title="Like Elastique's formant setting: without it, voices go darker when the key goes down and thinner when it goes up.">
              <input type="checkbox" checked={keepTone} onChange={() => onPitchOption({ keep_tone: !keepTone })} />
              <span>
                Keep tone
                <small>Voices don't turn thin or dark</small>
              </span>
            </label>
            {hasDrums && (
              <label title="Cymbals and snare stay bright. Speed changes still apply to them.">
                <input type="checkbox" checked={drumsKeepPitch} onChange={() => onPitchOption({ drums_keep_pitch: !drumsKeepPitch })} />
                <span>
                  Drums keep their pitch
                  <small>Key changes skip the drums</small>
                </span>
              </label>
            )}
            {!WEB && (
            <label title="Works out each key with Rubber Band's best engine (kept for next time). You hear the live version until it's ready; exports use it too.">
              <input type="checkbox" checked={hq} onChange={() => onPitchOption({ hq_pitch: !hq })} />
              <span>
                High quality
                <small>Slower the first time per key</small>
              </span>
            </label>
            )}
          </div>
        )}
      </section>

      <section aria-label="Loop">
        <div className="line">
          <span>Loop</span>
          <strong>{loop ? (loopBars ?? `${formatTime(loop.start, true)} to ${formatTime(loop.end, true)}`) : "not set"}</strong>
        </div>
        <div className="thirds">
          <button
            className={practice.loop_on && loop ? "on" : ""}
            aria-pressed={practice.loop_on && !!loop}
            disabled={!loop}
            title="Loop on or off (L key). Drag along the bar numbers to set it."
            onClick={() => setPractice((s) => ({ ...s, loop_on: !s.loop_on }))}
          >
            {practice.loop_on && loop ? "On" : "Off"}
          </button>
          <button title="Start the loop at the playhead (A key)" disabled={!ready} onClick={() => setLoopPoint("start")}>
            Start
          </button>
          <button title="End the loop at the playhead (B key)" disabled={!ready} onClick={() => setLoopPoint("end")}>
            End
          </button>
        </div>
        <label className="line" title="Hold Shift while dragging for no snap">
          Snap to
          <select
            value={hasBeats ? practice.snap : "off"}
            disabled={!hasBeats}
            onChange={(e) => setPractice((s) => ({ ...s, snap: e.target.value as PracticeSettings["snap"] }))}
          >
            <option value="bar">Bar</option>
            <option value="beat">Beat</option>
            <option value="off">Off</option>
          </select>
        </label>
      </section>

      <section aria-label="Click">
        <label className="check-line" title="C key">
          <input
            type="checkbox"
            checked={practice.click_on}
            disabled={!hasBeats}
            onChange={() => setPractice((s) => ({ ...s, click_on: !s.click_on }))}
          />
          Click on the beat
        </label>
        <input
          type="range"
          min={-40}
          max={6}
          step={1}
          value={practice.click_db}
          disabled={!hasBeats}
          aria-label="Click level"
          title="Click level"
          onChange={(e) => setPractice((s) => ({ ...s, click_db: Number(e.target.value) }))}
        />
      </section>

      {children}
    </aside>
  );
}
