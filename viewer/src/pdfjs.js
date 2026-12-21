// PDF.js parses PDFs in a web worker, and the app has to tell it where the
// worker script is served from (see the README). Everything that touches
// pdfjs-dist goes through this file, so tests can swap it for a fake, and
// pdfjs-dist is only downloaded the first time a PDF or thumbnail is shown.

let workerSrc;
let pdfjsPromise = null;
let loadedPdfjs = null;

export function getPdfjs() {
  if (loadedPdfjs) return Promise.resolve(loadedPdfjs);
  if (!pdfjsPromise) {
    pdfjsPromise = import("pdfjs-dist").then(
      (mod) => {
        if (workerSrc !== undefined) {
          mod.GlobalWorkerOptions.workerSrc = workerSrc;
        }
        loadedPdfjs = mod;
        return mod;
      },
      (error) => {
        pdfjsPromise = null;
        throw error;
      },
    );
  }
  return pdfjsPromise;
}

export function setWorkerSrc(src) {
  workerSrc = src;
  if (loadedPdfjs) {
    loadedPdfjs.GlobalWorkerOptions.workerSrc = src;
  }
}

// onProgress, if given, is called with { loaded, total } in bytes while the
// file downloads. total can be 0 or missing when the server doesn't say how
// big the file is.
//
// With fillable, PDF.js never evaluates code from the document, and the
// viewer never runs its scripts (see forms/index.jsx).
export function loadDocument(url, { onProgress, fillable = false } = {}) {
  let destroyed = false;
  let innerTask = null;

  const promise = getPdfjs().then((pdfjs) => {
    if (destroyed) return undefined;
    innerTask = pdfjs.getDocument(fillable ? { url, isEvalSupported: false } : { url });
    if (onProgress) {
      innerTask.onProgress = ({ loaded, total }) => {
        // Once destroyed, a download's progress no longer matters to anyone.
        if (!destroyed) onProgress({ loaded, total });
      };
    }
    return innerTask.promise;
  });

  return {
    promise,
    destroy: () => {
      destroyed = true;
      if (innerTask) innerTask.destroy();
    },
  };
}

export function renderTextLayer({ textContentSource, container, viewport }) {
  let cancelled = false;
  let layer = null;

  const promise = getPdfjs().then((pdfjs) => {
    if (cancelled) return undefined;
    layer = new pdfjs.TextLayer({ textContentSource, container, viewport });
    return layer.render();
  });

  return {
    promise,
    cancel: () => {
      cancelled = true;
      if (layer) layer.cancel();
    },
    // One span per text item, in the same order as the items, so the spans
    // can be moved into reading order afterwards (see structure.js).
    get textDivs() {
      return layer ? layer.textDivs : [];
    },
  };
}
