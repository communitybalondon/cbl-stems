import { useEffect, useState } from "react";
import type { Job } from "./api";

/** Live job list from the engine (Server-Sent Events). The browser reconnects by itself if it drops. */
export function useJobs(): { jobs: Job[]; connected: boolean } {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [connected, setConnected] = useState(true);
  useEffect(() => {
    const es = new EventSource("/api/events");
    es.onmessage = (e) => {
      setJobs(JSON.parse(e.data));
      setConnected(true);
    };
    es.onerror = () => setConnected(false);
    return () => es.close();
  }, []);
  return { jobs, connected };
}

export function activeJob(jobs: Job[], slug: string): Job | undefined {
  return jobs.find((j) => j.slug === slug && (j.state === "queued" || j.state === "running"));
}
