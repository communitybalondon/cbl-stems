import { api } from "./api";

// Quit / restart the packaged app from the browser (Quit button, "Restart now").
export type Lifecycle = "running" | "stopping" | "stopped" | "restarting";

let listener: (s: Lifecycle) => void = () => {};
export function onLifecycle(f: (s: Lifecycle) => void) {
  listener = f;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function quitApp(restart = false) {
  listener(restart ? "restarting" : "stopping");
  try {
    await api.quit(restart);
  } catch {
    /* it may stop before it answers */
  }
  if (!restart) {
    await sleep(1200);
    listener("stopped");
    window.close(); // closes CBL Stems' own window; a normal browser tab stays (and says it has stopped)
    return;
  }
  // Restarting: wait until the engine answers again, then reload the page.
  await sleep(1500);
  const until = Date.now() + 180_000;
  while (Date.now() < until) {
    try {
      const r = await fetch("/api/songs", { cache: "no-store" });
      if (r.ok) {
        window.location.reload();
        return;
      }
    } catch {
      /* not back yet */
    }
    await sleep(700);
  }
  listener("stopped");
}
