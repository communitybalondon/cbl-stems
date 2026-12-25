import { useEffect, useState } from "react";
import type { Job } from "./api";
import { WEB } from "./request";

/** This page's id: the engine uses it to know which window is the active one. */
export const PAGE_ID =
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2) + Date.now().toString(36);

/** Fired when another window takes over (the player listens and pauses). */
export const INACTIVE_EVENT = "cbl-stems-inactive";

/** Live job list from the engine (Server-Sent Events), and whether this page is the
 *  active one (CBL Stems open in two windows: only the newest one, or the one where
 *  "Use it here" was pressed, is). The browser reconnects by itself if it drops. */
export function useJobs(): { jobs: Job[]; connected: boolean; active: boolean } {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [connected, setConnected] = useState(true);
  const [active, setActive] = useState(true);
  useEffect(() => {
    if (WEB) return; // nothing to wait for
    const es = new EventSource(`/api/events?page=${encodeURIComponent(PAGE_ID)}`);
    es.onmessage = (e) => {
      setJobs(JSON.parse(e.data));
      setConnected(true);
    };
    es.addEventListener("active", (e) => {
      const page = JSON.parse((e as MessageEvent).data).page as string | null;
      const mine = !page || page === PAGE_ID;
      setActive(mine);
      if (!mine) window.dispatchEvent(new Event(INACTIVE_EVENT));
    });
    es.onerror = () => setConnected(false);
    return () => es.close();
  }, []);
  return { jobs, connected, active };
}

export function activeJob(jobs: Job[], slug: string): Job | undefined {
  return jobs.find((j) => j.slug === slug && (j.state === "queued" || j.state === "running"));
}
