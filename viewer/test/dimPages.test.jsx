import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DIM_PAGE_COLORS, dimColor } from "../src/dimColors.js";
import { resetDimPagesForTests } from "../src/dimPages.js";
import PdfThumbnail from "../src/PdfThumbnail.jsx";
import PdfViewer from "../src/PdfViewer.jsx";
import { loadDocument, renderTextLayer } from "../src/pdfjs.js";
import { fakePdf, loadingTask } from "./fakePdf.js";

vi.mock("../src/pdfjs.js", () => ({
  loadDocument: vi.fn(),
  renderTextLayer: vi.fn(({ textContentSource, container }) => {
    const textDivs = textContentSource.items.map((item) => {
      const span = document.createElement("span");
      span.textContent = item.str;
      container.appendChild(span);
      return span;
    });
    return { promise: Promise.resolve(), cancel: vi.fn(), textDivs };
  }),
}));

const PAGE = { width: 600, height: 800, text: "Sample notice text" };
const dimButton = () => screen.getByRole("button", { name: "Dim pages" });
const viewer = () => document.querySelector(".ptk-viewer");
const canvasOf = (number) => document.querySelector(`[data-page="${number}"] > canvas`);
const rendersOf = (page) => page.render.mock.calls.map(([options]) => options);
const lastRender = (page) => rendersOf(page).at(-1);

// The filter an element is dimmed with (see viewer.css), if it says.
const filterVariable = (el) => el.style.getPropertyValue("--ptk-dim-filter");
const filterOf = (el) => {
  const id = filterVariable(el).match(/^url\(#(.+)\)$/)?.[1];
  return id ? document.getElementById(id) : null;
};
const picturesIn = (filter) =>
  [...filter.querySelectorAll("feComponentTransfer[data-kind]")].map((step) => ({
    kind: step.getAttribute("data-kind"),
    left: Number(step.getAttribute("x")),
    top: Number(step.getAttribute("y")),
    width: Number(step.getAttribute("width")),
    height: Number(step.getAttribute("height")),
  }));

// A page with a photo and a highlight, as PDF.js would describe them. The
// photo is the top-left quarter of the page; the highlight is a line of text.
function withPictures(page, { photo = [0, 0, 0.5, 0, 0, 0.5], annotations } = {}) {
  const { width, height } = page.getViewport({ scale: 1 });
  page.getViewport = ({ scale }) => ({
    width: width * scale,
    height: height * scale,
    convertToViewportPoint: (x, y) => [x * scale, (height - y) * scale],
  });
  // PDF.js fills this in on the first drawing with recordImages.
  page.imageCoordinates = new Float32Array(photo);
  page.getAnnotations = vi.fn(
    async () =>
      annotations ?? [{ subtype: "Highlight", annotationFlags: 4, rect: [60, 400, 300, 420] }],
  );
  return page;
}

// prefers-color-scheme, which jsdom doesn't have.
function systemTheme(dark) {
  const listeners = new Set();
  const query = {
    matches: dark,
    addEventListener: (type, listener) => listeners.add(listener),
    removeEventListener: (type, listener) => listeners.delete(listener),
  };
  window.matchMedia = vi.fn(() => query);
  return {
    change(nextDark) {
      query.matches = nextDark;
      listeners.forEach((listener) => listener());
    },
  };
}

let pdf;

beforeEach(() => {
  pdf = fakePdf([PAGE, PAGE, PAGE]);
  loadDocument.mockReset();
  renderTextLayer.mockClear();
  loadDocument.mockImplementation(() => loadingTask(pdf));
});

afterEach(() => {
  vi.restoreAllMocks();
  delete window.matchMedia;
});

async function openViewer(props = {}) {
  const result = render(<PdfViewer url="/notice.pdf" {...props} />);
  await screen.findByText("100%");
  await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
  return result;
}

function expectDimmed(dimmed) {
  expect(dimButton()).toHaveAttribute("aria-pressed", String(dimmed));
  if (dimmed) {
    expect(viewer()).toHaveAttribute("data-dim-pages", "true");
    expect(filterOf(viewer()).tagName).toBe("filter");
  } else {
    expect(viewer()).not.toHaveAttribute("data-dim-pages");
    expect(filterVariable(viewer())).toBe("");
    expect(document.querySelector(".ptk-dim-filter")).toBeNull();
  }
}

describe("Dim pages: the default follows the theme", () => {
  it("is off in the light theme", async () => {
    await openViewer({ theme: "light" });
    expectDimmed(false);
  });

  it("is on in the dark theme, with the viewer's filter", async () => {
    await openViewer({ theme: "dark" });
    expectDimmed(true);
    const filter = filterOf(viewer());
    expect(filter.closest("svg")).toHaveAttribute("aria-hidden", "true");
    expect(filter.querySelectorAll("feComponentTransfer")).toHaveLength(3);
  });

  it("gives each viewer a filter of its own", async () => {
    render(
      <>
        <PdfViewer url="/old.pdf" theme="dark" />
        <PdfViewer url="/new.pdf" theme="dark" />
      </>,
    );
    await waitFor(() => expect(document.querySelectorAll(".ptk-viewer")).toHaveLength(2));
    const [first, second] = document.querySelectorAll(".ptk-viewer");
    expect(filterOf(first)).not.toBeNull();
    expect(filterOf(second)).not.toBeNull();
    expect(filterOf(first)).not.toBe(filterOf(second));
  });

  it('follows the system with theme="auto", also when the system changes', async () => {
    const system = systemTheme(true);
    await openViewer({ theme: "auto" });
    expectDimmed(true);

    act(() => system.change(false));
    expectDimmed(false);
  });

  it("is off with theme auto on a light system, and with no matchMedia at all", async () => {
    systemTheme(false);
    const { unmount } = await openViewer();
    expectDimmed(false);
    unmount();

    delete window.matchMedia;
    await openViewer();
    expectDimmed(false);
  });

  it("can be set by the app with the dimPages prop", async () => {
    const { rerender } = await openViewer({ theme: "dark", dimPages: false });
    expectDimmed(false);

    rerender(<PdfViewer url="/notice.pdf" theme="light" dimPages />);
    expectDimmed(true);
  });
});

describe("Dim pages: the toolbar button", () => {
  it("is a toggle button that dims and undims the pages", async () => {
    const user = userEvent.setup();
    await openViewer({ theme: "light" });
    const button = dimButton();
    expect(button).toHaveAttribute("title", "Dim pages");
    expect(button.querySelector("svg")).toHaveClass("ptk-icon");

    await user.click(button);
    expectDimmed(true);
    expect(button).toHaveFocus();

    await user.click(button);
    expectDimmed(false);
  });

  it("never draws a page again: the browser dims what's already drawn", async () => {
    const user = userEvent.setup();
    pdf = fakePdf(Array(12).fill(PAGE));
    await openViewer({ theme: "light" });
    // Pages 1 and 2 are on screen; 1 to 5 have text.
    await waitFor(() => expect(renderTextLayer).toHaveBeenCalledTimes(5));
    await waitFor(() => expect(pdf.pages[1].render).toHaveBeenCalledTimes(1));
    const canvas = canvasOf(1);
    const { width, height } = canvas;
    const textLoads = pdf.pages.map((page) => page.getTextContent.mock.calls.length);

    await user.click(dimButton());
    await user.click(dimButton());
    await user.click(dimButton());

    for (const page of pdf.pages.slice(0, 2)) expect(page.render).toHaveBeenCalledTimes(1);
    for (const page of pdf.pages.slice(2)) expect(page.render).not.toHaveBeenCalled();
    // Not even cleared.
    expect(canvasOf(1)).toBe(canvas);
    expect([canvas.width, canvas.height]).toEqual([width, height]);
    expect(renderTextLayer).toHaveBeenCalledTimes(5);
    expect(pdf.pages.map((page) => page.getTextContent.mock.calls.length)).toEqual(textLoads);
  });

  it("asks PDF.js where the images go, so pages can be dimmed without drawing them again", async () => {
    await openViewer({ theme: "light" });
    expect(lastRender(pdf.pages[0])).toEqual({
      canvas: canvasOf(1),
      viewport: expect.anything(),
      recordImages: true,
    });
  });

  it("never cancels a drawing that's done, which in PDF.js would darken it twice", async () => {
    const user = userEvent.setup();
    await openViewer({ theme: "dark" });
    const done = pdf.pages[0].render.mock.results[0].value;
    await act(async () => done.promise);

    // Zooming starts a new drawing and stops the old one if it's still going.
    await user.click(screen.getByLabelText("Zoom in"));
    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalledTimes(2));
    expect(done.cancel).not.toHaveBeenCalled();
  });
});

describe("Dim pages: photos, logos and highlights keep their colours", () => {
  it("leaves a page's photos and highlights out of the dimming", async () => {
    withPictures(pdf.pages[0]);
    await openViewer({ theme: "dark" });

    const canvas = canvasOf(1);
    await waitFor(() => expect(filterVariable(canvas)).toBe(`url(#${filterOf(canvas)?.id})`));
    const filter = filterOf(canvas);
    expect(filter.id).not.toBe(filterOf(viewer()).id);
    // The page is 600 x 800 points; the highlight is 240 x 20 of them.
    const [photo, highlight] = picturesIn(filter);
    expect(photo).toMatchObject({ kind: "image" });
    expect(photo.left).toBeCloseTo(0.001);
    expect(photo.width).toBeCloseTo(0.498);
    expect(highlight).toEqual({
      kind: "highlight",
      left: expect.closeTo(60 / 600),
      top: expect.closeTo(380 / 800),
      width: expect.closeTo(240 / 600),
      height: expect.closeTo(20 / 800),
    });
    // Each is merged back over the dimmed page.
    expect(
      [...filter.querySelectorAll("feMergeNode")].map((node) => node.getAttribute("in")),
    ).toEqual(["dimmed", "picture0", "picture1"]);
    // Only drawn the once.
    expect(pdf.pages[0].render).toHaveBeenCalledTimes(1);
    expect(pdf.pages[0].getAnnotations).toHaveBeenCalledWith({ intent: "display" });
  });

  it("uses the viewer's filter for a page with nothing to leave out", async () => {
    withPictures(pdf.pages[0], { photo: [], annotations: [] });
    await openViewer({ theme: "dark" });
    await waitFor(() =>
      expect(pdf.pages[0].getAnnotations).toHaveBeenCalledWith({
        intent: "display",
      }),
    );
    expect(filterVariable(canvasOf(1))).toBe("");
    expect(document.querySelectorAll(".ptk-dim-filter")).toHaveLength(1);
  });

  it("dims a scanned page: an image covering the whole page is the page", async () => {
    withPictures(pdf.pages[0], { photo: [0, 0, 1, 0, 0, 1], annotations: [] });
    await openViewer({ theme: "dark" });
    await waitFor(() =>
      expect(pdf.pages[0].getAnnotations).toHaveBeenCalledWith({
        intent: "display",
      }),
    );
    expect(filterVariable(canvasOf(1))).toBe("");
  });

  it("only looks for them once the page is dimmed, and only once", async () => {
    const user = userEvent.setup();
    withPictures(pdf.pages[0]);
    await openViewer({ theme: "light" });
    await act(async () => {});

    const getAnnotations = pdf.pages[0].getAnnotations;

    const dimmingCalls = () =>
      getAnnotations.mock.calls.filter(([options]) => options?.intent === "display");

    expect(getAnnotations).toHaveBeenCalledTimes(1);
    expect(dimmingCalls()).toHaveLength(0);

    await user.click(dimButton());
    await waitFor(() => expect(filterOf(canvasOf(1))).not.toBeNull());

    expect(dimmingCalls()).toHaveLength(1);

    await user.click(dimButton());
    expect(filterVariable(canvasOf(1))).toBe("");

    await user.click(dimButton());
    expect(filterOf(canvasOf(1))).not.toBeNull();

    expect(dimmingCalls()).toHaveLength(1);
    expect(getAnnotations).toHaveBeenCalledTimes(2);
    expect(pdf.pages[0].render).toHaveBeenCalledTimes(1);
  });

  it("dims the whole page if PDF.js can't say where they are", async () => {
    withPictures(pdf.pages[0]);
    pdf.pages[0].getAnnotations = vi.fn(async () => {
      throw new Error("broken annotation");
    });
    delete pdf.pages[0].imageCoordinates;
    await openViewer({ theme: "dark" });
    await waitFor(() =>
      expect(pdf.pages[0].getAnnotations).toHaveBeenCalledWith({
        intent: "display",
      }),
    );
    await act(async () => {});
    expect(filterVariable(canvasOf(1))).toBe("");
    expect(viewer()).toHaveAttribute("data-dim-pages", "true");
  });

  it("does the same for the sharp slice drawn when zoomed in", async () => {
    const originalDpr = window.devicePixelRatio;
    window.devicePixelRatio = 3;
    const user = userEvent.setup();
    try {
      // A photo over the whole top half, so it's in the slice wherever it is.
      withPictures(pdf.pages[0], { photo: [0, 0, 1, 0, 0, 0.5], annotations: [] });
      await openViewer({ theme: "dark" });
      for (let i = 0; i < 5; i += 1) await user.click(screen.getByLabelText("Zoom in"));
      await waitFor(() =>
        expect(document.querySelector(".ptk-page-tile")?.style.visibility).toBe("visible"),
      );
      const tile = document.querySelector(".ptk-page-tile");
      await waitFor(() => expect(filterOf(tile)).not.toBeNull());

      const [photo] = picturesIn(filterOf(tile));
      expect(filterOf(tile).id).toBe(`${filterOf(canvasOf(1)).id}-tile`);
      // In fractions of the slice, which is smaller than the page.
      expect(photo.width).toBeGreaterThan(1);
    } finally {
      window.devicePixelRatio = originalDpr;
    }
  });
});

describe("Dim pages: the reader's choice", () => {
  it("is remembered, and wins over the theme next time", async () => {
    const user = userEvent.setup();
    const { unmount } = await openViewer({ theme: "light" });
    await user.click(dimButton());
    expect(window.localStorage.getItem("ptk-dim-pages")).toBe("true");
    unmount();

    // As if the page had been reloaded.
    resetDimPagesForTests();
    await openViewer({ theme: "light" });
    expectDimmed(true);
  });

  it("turned off is remembered too, also against the dark theme and the prop", async () => {
    window.localStorage.setItem("ptk-dim-pages", "false");
    await openViewer({ theme: "dark", dimPages: true });
    expectDimmed(false);
  });

  it("still works when storage can't be used", async () => {
    const user = userEvent.setup();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    await openViewer({ theme: "light" });
    expectDimmed(false);

    await user.click(dimButton());
    expectDimmed(true);
  });

  it("applies to every viewer on the page, like both sides of a comparison", async () => {
    const user = userEvent.setup();
    render(
      <>
        <PdfViewer url="/old.pdf" theme="light" />
        <PdfViewer url="/new.pdf" theme="light" />
      </>,
    );
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Dim pages" })).toHaveLength(2),
    );
    const [first, second] = screen.getAllByRole("button", { name: "Dim pages" });

    await user.click(first);
    expect(second).toHaveAttribute("aria-pressed", "true");
    for (const el of document.querySelectorAll(".ptk-viewer")) {
      expect(el).toHaveAttribute("data-dim-pages", "true");
    }
  });

  it("follows a choice made in another tab", async () => {
    await openViewer({ theme: "light" });
    act(() => {
      window.localStorage.setItem("ptk-dim-pages", "true");
      window.dispatchEvent(new StorageEvent("storage", { key: "ptk-dim-pages" }));
    });
    expectDimmed(true);
  });
});

describe("Dim pages: the PDF itself is unchanged", () => {
  it("leaves thumbnails and the download link as they are", async () => {
    window.localStorage.setItem("ptk-dim-pages", "true");
    const thumbnailPdf = fakePdf([PAGE]);
    loadDocument.mockImplementation((url) =>
      loadingTask(url === "/thumb.pdf" ? thumbnailPdf : pdf),
    );

    render(
      <>
        <PdfThumbnail url="/thumb.pdf" width={100} />
        <PdfViewer url="/notice.pdf" />
      </>,
    );
    await waitFor(() => expect(thumbnailPdf.pages[0].render).toHaveBeenCalled());
    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());

    expect(viewer()).toHaveAttribute("data-dim-pages", "true");
    // The thumbnail is drawn as before, outside any dimmed viewer.
    const thumbnailCanvas = document.querySelector(".ptk-thumbnail canvas");
    expect(lastRender(thumbnailPdf.pages[0])).toEqual({
      canvas: thumbnailCanvas,
      viewport: expect.anything(),
    });
    expect(thumbnailCanvas.closest("[data-dim-pages]")).toBeNull();
    expect(filterVariable(thumbnailCanvas)).toBe("");
    // The download is the PDF itself.
    expect(screen.getByText("Download")).toHaveAttribute("href", "/notice.pdf");
  });
});

// WCAG contrast, worked out from the colours in viewer.css. A see-through
// colour is laid over what's under it first, as the browser would.
describe("Dim pages: contrast on a dimmed page", () => {
  // Read as a file: CSS imports are empty in tests.
  const css = readFileSync(
    join(dirname(fileURLToPath(import.meta.url)), "../src/viewer.css"),
    "utf8",
  );
  const block = css.match(/\.ptk-viewer\[data-dim-pages\] \{([^}]*)\}/)[1];
  const variable = (name) => block.match(new RegExp(`--${name}:\\s*([^;]+);`))[1].trim();
  const selection = css.match(
    /\[data-dim-pages\] \.ptk-page \.textLayer ::selection \{\s*background: ([^;]+);/,
  )[1];

  function parse(color) {
    const hex = color.match(/^#([0-9a-f]{6})$/i);
    if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)).concat(1);
    const [r, g, b, a] = color
      .match(/^rgba\(([^)]+)\)$/)[1]
      .split(",")
      .map(Number);
    return [r, g, b, a];
  }
  const over = (top, under) => {
    const [r, g, b, a] = parse(top);
    const base = Array.isArray(under) ? under : parse(under);
    return [r, g, b].map((c, i) => a * c + (1 - a) * base[i]);
  };
  const luminance = (rgb) => {
    const [r, g, b] = rgb.map((c) => {
      const s = c / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contrast = (a, b) => {
    const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (high + 0.05) / (low + 0.05);
  };

  const page = parse(DIM_PAGE_COLORS.background).slice(0, 3);
  const text = parse(DIM_PAGE_COLORS.foreground).slice(0, 3);

  it("uses the same page colour as the filter, so pages not drawn yet match", () => {
    expect(variable("ptk-page-background").toLowerCase()).toBe(DIM_PAGE_COLORS.background);
    expect(variable("ptk-dim-text").toLowerCase()).toBe(DIM_PAGE_COLORS.foreground);
    expect(dimColor([255, 255, 255])).toEqual(page);
    expect(dimColor([0, 0, 0])).toEqual(text);
  });

  it("only dims pages on screen: printing shows them as they are", () => {
    const print = css.slice(css.indexOf("@media print"));
    expect(print).toMatch(/\[data-dim-pages\] \.ptk-page > canvas \{\s*filter: none;/);
  });

  it("has text that's easy to read (at least 7:1)", () => {
    expect(contrast(text, page)).toBeGreaterThanOrEqual(7);
  });

  it("keeps selected text readable, and the selection visible", () => {
    // The text layer is see-through: the selection tints the drawn text too.
    expect(contrast(over(selection, text), over(selection, page))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(over(selection, page), page)).toBeGreaterThanOrEqual(3);
  });

  it("shows highlights clearly, with readable text under them", () => {
    for (const kind of ["added", "removed", "changed"]) {
      const border = over(variable(`ptk-dim-${kind}`), page);
      const fill = variable(`ptk-dim-${kind}-fill`);
      expect(contrast(border, page), kind).toBeGreaterThanOrEqual(3);
      expect(contrast(over(fill, text), over(fill, page)), kind).toBeGreaterThanOrEqual(4.5);
      // The "+", "−" or "~" label on the active highlight.
      expect(
        contrast(parse(variable("ptk-dim-label-text")).slice(0, 3), border),
        kind,
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("shows focus outlines and messages on the page clearly", () => {
    expect(contrast(over(variable("ptk-dim-focus"), page), page)).toBeGreaterThanOrEqual(3);
    expect(contrast(over(variable("ptk-dim-text"), page), page)).toBeGreaterThanOrEqual(4.5);
  });
});
