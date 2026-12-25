import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import pkg from "./package.json" with { type: "json" };

// `npm run build` writes the app into the Python package, so `cbl-stems app`
// can serve it without Node installed. The built files are committed to git.
// It also builds the web version (--mode web, into web_player/): the same code, reading songs from
// files instead of the engine. Its addresses are relative, so it works in any folder of a website;
// icons and music fonts aren't copied twice (web_export.py takes them from web/).
// `npm run dev` (for working on the UI) forwards /api to a running `cbl-stems app`.
export default defineConfig(({ mode }) => {
  const web = mode === "web";
  return {
    plugins: [react()],
    base: web ? "./" : "/",
    define: { __VERSION__: JSON.stringify(pkg.version) },
    build: {
      outDir: web ? "../src/cbl_stems/web_player" : "../src/cbl_stems/web",
      emptyOutDir: true,
      copyPublicDir: !web,
    },
    server: {
      proxy: { "/api": "http://127.0.0.1:8765" },
    },
  };
});
