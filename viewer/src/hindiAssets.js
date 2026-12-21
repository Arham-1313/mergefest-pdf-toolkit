// Writing Hindi, or ₹, into a filled-in copy needs two files the app serves:
// harfbuzz.wasm and the Noto Devanagari font, which the library build copies
// to dist/hindi (see the README). Like setWorkerSrc(), the app says once,
// before rendering, which folder they're in. A fillable viewer fetches them
// the first time someone types such text, and never before.

let hindiAssetsUrl;

export function setHindiAssetsUrl(url) {
  hindiAssetsUrl = url;
}

export function getHindiAssetsUrl() {
  return hindiAssetsUrl;
}
