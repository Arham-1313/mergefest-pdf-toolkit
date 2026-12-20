import fs from "node:fs";
import path from "node:path";

// The built stylesheet is imported into other apps' pages, so it must stay
// small and must not carry PDF.js's own viewer stylesheet, whose global rules
// (`:root { color-scheme: light dark }`, `.dialog`, ...) restyle the app
// around the viewer. It was 456 kB when it did.
const MAX_BYTES = 30 * 1024;
const file = path.resolve("dist/pdf-toolkit-viewer.css");
const css = fs.readFileSync(file, "utf8");
const size = Buffer.byteLength(css);

if (size > MAX_BYTES) {
  console.error(`dist/pdf-toolkit-viewer.css is ${size} bytes, over the ${MAX_BYTES} byte limit.`);
  process.exit(1);
}

const forbidden = [":root", ".pdfViewer", ".annotationLayer", ".dialog", ".canvasWrapper"];
for (const marker of forbidden) {
  if (css.includes(marker)) {
    console.error(`dist/pdf-toolkit-viewer.css must not contain PDF.js's viewer rules (${marker})`);
    process.exit(1);
  }
}

console.log(`OK: dist/pdf-toolkit-viewer.css is ${size} bytes and has no PDF.js viewer rules.`);
