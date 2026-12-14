import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run build` writes the app into the Python package, so `cbl-stems app`
// can serve it without Node installed. The built files are committed to git.
// `npm run dev` (for working on the UI) forwards /api to a running `cbl-stems app`.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/cbl_stems/web",
    emptyOutDir: true,
  },
  server: {
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
});
