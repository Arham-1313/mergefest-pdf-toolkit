import { vi } from "vitest";

// Just enough of PDF.js's document and page objects for the components.
// `info` and `xmp` are what getMetadata() returns: the document info
// dictionary and the XMP metadata, e.g. { "dc:title": "..." }. `outline` is what
// getOutline() returns: PDF.js's entries, each with a title, a dest or url, and items.
export function fakePdf(sizes, { info = {}, xmp = null, outline } = {}) {
  const pages = sizes.map(({ width, height, text = "", annotations = [] }) => ({
    getViewport: ({ scale }) => ({
      width: width * scale,
      height: height * scale,
      viewBox: [0, 0, width, height],
      transform: [scale, 0, 0, -scale, 0, height * scale],
    }),
    getAnnotations: vi.fn(async () => annotations),
    render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    // One text item for the page's text, or none for a scanned page.
    getTextContent: vi.fn(async () => ({
      items: text
        ? [
            {
              str: text,
              transform: [10, 0, 0, 10, 50, 700],
              width: 10 * text.length,
              hasEOL: false,
            },
          ]
        : [],
    })),
  }));
  return {
    numPages: pages.length,
    pages,
    getPage: vi.fn(async (number) => pages[number - 1]),
    // Only a PDF with an `outline` answers, as a PDF that has none doesn't change anything else.
    ...(outline === undefined ? {} : { getOutline: vi.fn(async () => outline) }),
    getMetadata: vi.fn(async () => ({
      info,
      metadata: xmp ? { get: (name) => xmp[name] ?? null } : null,
    })),
  };
}

export function loadingTask(result) {
  return {
    promise: result instanceof Error ? Promise.reject(result) : Promise.resolve(result),
    destroy: vi.fn(),
  };
}

// A loading task the test drives by hand. Use `load` as loadDocument's mock,
// then call report(), succeed() or fail() whenever the test wants.
export function downloadTask() {
  const download = { onProgress: null, destroy: vi.fn() };
  download.promise = new Promise((resolve, reject) => {
    download.succeed = resolve;
    download.fail = reject;
  });
  download.load = (url, { onProgress } = {}) => {
    download.onProgress = onProgress;
    return { promise: download.promise, destroy: download.destroy };
  };
  download.report = (loaded, total) => download.onProgress({ loaded, total });
  return download;
}
