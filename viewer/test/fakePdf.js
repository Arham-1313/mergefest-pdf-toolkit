import { vi } from "vitest";

// Just enough of PDF.js's document and page objects for the components.
// `info` and `xmp` are what getMetadata() returns: the document info
// dictionary and the XMP metadata, e.g. { "dc:title": "..." }.
export function fakePdf(sizes, { info = {}, xmp = null } = {}) {
  const pages = sizes.map(({ width, height, text = "" }) => ({
    getViewport: ({ scale }) => ({ width: width * scale, height: height * scale }),
    render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    streamTextContent: vi.fn(() => text),
  }));
  return {
    numPages: pages.length,
    pages,
    getPage: vi.fn(async (number) => pages[number - 1]),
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
