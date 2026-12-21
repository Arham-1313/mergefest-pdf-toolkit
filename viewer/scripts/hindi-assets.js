import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// The files a fillable viewer fetches to write Hindi into a filled-in copy
// (see src/hindiAssets.js), with the font's licence, which goes with it.
const FILES = {
  "harfbuzz.wasm": "../node_modules/harfbuzzjs/dist/harfbuzz.wasm",
  "NotoSansDevanagari-Regular.ttf": "../assets/hindi/NotoSansDevanagari-Regular.ttf",
  "OFL.txt": "../assets/hindi/OFL.txt",
};

const paths = Object.entries(FILES).map(([name, path]) => [
  name,
  fileURLToPath(new URL(path, import.meta.url)),
]);

// A Vite plugin that puts the files in `folder` of the build, and serves them
// from there while developing.
export default function hindiAssets(folder = "hindi") {
  return {
    name: "pdf-toolkit-hindi-assets",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const wanted = (request.url ?? "").split("?")[0];
        const file = paths.find(([name]) => wanted.endsWith(`/${folder}/${name}`));
        if (!file) return next();
        response.setHeader(
          "Content-Type",
          file[0].endsWith(".wasm") ? "application/wasm" : "application/octet-stream",
        );
        response.end(readFileSync(file[1]));
        return undefined;
      });
    },
    generateBundle(output) {
      // The library is built as ES and CommonJS into one folder: once is enough.
      if (output.format === "cjs") return;
      for (const [name, path] of paths) {
        this.emitFile({ type: "asset", fileName: `${folder}/${name}`, source: readFileSync(path) });
      }
    },
  };
}
