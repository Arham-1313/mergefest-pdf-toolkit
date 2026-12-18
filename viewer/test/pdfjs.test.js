import { beforeEach, describe, expect, it, vi } from "vitest";

describe("pdfjs lazy loader", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it("does not load pdfjs-dist when setWorkerSrc is called", async () => {
    const importMock = vi.fn();
    vi.doMock("pdfjs-dist", () => {
      importMock();
      return { GlobalWorkerOptions: {}, getDocument: vi.fn(), TextLayer: vi.fn() };
    });

    const { setWorkerSrc } = await import("../src/pdfjs.js");
    const result = setWorkerSrc("/pdf.worker.mjs");

    expect(result).toBeUndefined();
    expect(importMock).not.toHaveBeenCalled();
  });

  it("loads pdfjs-dist once when 20 documents are requested together", async () => {
    let factoryCalls = 0;
    const GlobalWorkerOptions = {};
    const getDocument = vi.fn(({ url }) => ({
      promise: Promise.resolve({ url }),
      destroy: vi.fn(),
    }));

    vi.doMock("pdfjs-dist", () => {
      factoryCalls += 1;
      return { GlobalWorkerOptions, getDocument, TextLayer: vi.fn() };
    });

    const { loadDocument, setWorkerSrc } = await import("../src/pdfjs.js");
    setWorkerSrc("/pdf.worker.mjs");

    const tasks = Array.from({ length: 20 }, (_, i) => loadDocument(`/notice-${i + 1}.pdf`));
    const results = await Promise.all(tasks.map((t) => t.promise));

    expect(factoryCalls).toBe(1);
    expect(GlobalWorkerOptions.workerSrc).toBe("/pdf.worker.mjs");
    expect(getDocument).toHaveBeenCalledTimes(20);
    expect(results[0]).toEqual({ url: "/notice-1.pdf" });
  });

  it("retries loading pdfjs-dist after a failed import", async () => {
    const getDocument = vi.fn(({ url }) => ({
      promise: Promise.resolve({ url }),
      destroy: vi.fn(),
    }));

    vi.doMock("pdfjs-dist", () => {
      throw new Error("Failed to fetch dynamically imported module");
    });

    const { loadDocument } = await import("../src/pdfjs.js");

    await expect(loadDocument("/first.pdf").promise).rejects.toThrow();

    vi.doMock("pdfjs-dist", () => ({ GlobalWorkerOptions: {}, getDocument, TextLayer: vi.fn() }));

    const second = await loadDocument("/second.pdf").promise;
    expect(getDocument).toHaveBeenCalledTimes(1);
    expect(second).toEqual({ url: "/second.pdf" });
  });

  it("does not start downloading the PDF if destroyed while pdfjs-dist is still loading", async () => {
    const getDocument = vi.fn(() => ({
      promise: Promise.resolve({}),
      destroy: vi.fn(),
    }));

    vi.doMock("pdfjs-dist", () => ({
      GlobalWorkerOptions: {},
      getDocument,
      TextLayer: vi.fn(),
    }));

    const { loadDocument } = await import("../src/pdfjs.js");
    const task = loadDocument("/cancelled.pdf");
    task.destroy();

    await task.promise;
    expect(getDocument).not.toHaveBeenCalled();
  });

  it("destroys the inner PDF.js task when destroyed after loading started", async () => {
    const innerDestroy = vi.fn();
    const getDocument = vi.fn(() => ({
      promise: new Promise(() => {}),
      destroy: innerDestroy,
    }));

    vi.doMock("pdfjs-dist", () => ({
      GlobalWorkerOptions: {},
      getDocument,
      TextLayer: vi.fn(),
    }));

    const { loadDocument } = await import("../src/pdfjs.js");
    const task = loadDocument("/active.pdf");
    await vi.waitFor(() => expect(getDocument).toHaveBeenCalledTimes(1));
    task.destroy();

    expect(innerDestroy).toHaveBeenCalledTimes(1);
  });

  it("passes download progress on, and stops once destroyed", async () => {
    const task = { promise: new Promise(() => {}), destroy: vi.fn() };
    vi.doMock("pdfjs-dist", () => ({
      GlobalWorkerOptions: {},
      getDocument: () => task,
      TextLayer: vi.fn(),
    }));
    const { loadDocument } = await import("../src/pdfjs.js");
    const onProgress = vi.fn();

    const loading = loadDocument("/notice.pdf", { onProgress });
    await vi.waitFor(() => expect(task.onProgress).toBeTypeOf("function"));
    task.onProgress({ loaded: 50, total: 100 });
    loading.destroy();
    task.onProgress({ loaded: 80, total: 100 });

    expect(onProgress).toHaveBeenCalledTimes(1);
    expect(onProgress).toHaveBeenCalledWith({ loaded: 50, total: 100 });
  });
});
