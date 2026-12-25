import type { ReactNode } from "react";
import { webRequest } from "./web";

/** True in the web version (npm run build makes it from this same code, with --mode web): it only
 *  reads and plays songs exported from the app. */
export const WEB = import.meta.env.MODE === "web";

/** fetch() for the engine's /api addresses; in the web version they're answered from files. */
export const request: (url: string, init?: RequestInit) => Promise<Response> = WEB ? webRequest : (url, init) => fetch(url, init);

/** A file made by the engine, to download. */
export function FileLink({ url, title, children }: { url: string; title?: string; children: ReactNode }) {
  if (!WEB)
    return (
      <a className="button" href={url} title={title}>
        {children}
      </a>
    );
  return (
    <button title={title} onClick={() => void save(url)}>
      {children}
    </button>
  );
}

async function save(url: string) {
  const r = await request(url);
  if (!r.ok) return;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = decodeURIComponent(r.headers.get("X-Name") ?? "file").replace(/[\\/:*?"<>|]/g, " ");
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

/** Print a page of HTML (the web version's chord chart; "Save as PDF" is in the print window). */
export function printHtml(html: string, title: string) {
  const frame = document.createElement("iframe");
  frame.style.cssText = "position:fixed;width:0;height:0;border:0;right:0;bottom:0";
  frame.onload = () => {
    const w = frame.contentWindow!;
    const before = document.title;
    document.title = title; // the PDF's suggested name
    w.onafterprint = () => {
      document.title = before;
      frame.remove();
    };
    w.focus();
    w.print();
  };
  frame.srcdoc = html;
  document.body.append(frame);
}
