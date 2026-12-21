import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import hindiAssets from "../scripts/hindi-assets.js";

const here = (path) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here("."),
  // The made-up notices in samples/ are served as they are, for when the
  // Django backend isn't running.
  publicDir: here("../../samples"),
  // The demo serves the Hindi files from /hindi/, like an app would.
  plugins: [react({ jsxRuntime: "classic" }), hindiAssets()],
  server: {
    proxy: {
      "/api/": "http://127.0.0.1:8000",
    },
  },
  build: {
    outDir: here("../dist-demo"),
    emptyOutDir: true,
  },
});
