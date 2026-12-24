import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PdfThumbnail from "../src/PdfThumbnail.jsx";
import PdfViewer from "../src/PdfViewer.jsx";
import { MISSING_HINDI_MESSAGE } from "../src/forms/errors.js";
import { fillCopy } from "../src/forms/save.js";
import { setHindiAssetsUrl } from "../src/hindiAssets.js";
import { loadDocument } from "../src/pdfjs.js";
import { loadingTask } from "./fakePdf.js";

const { formCode, layers, shaperLoads, WIDGET } = vi.hoisted(() => ({
  formCode: { loads: 0 },
  layers: [],
  shaperLoads: [],
  WIDGET: 20,
}));

// Stands in for PDF.js's AnnotationLayer: one text input per widget, read
// from and written to the annotation storage like PDF.js does.
class FakeAnnotationLayer {
  constructor(params) {
    this.params = params;
    this.update = vi.fn();
    this.refreshCanvases = vi.fn();
    this.destroy = vi.fn(() => params.div.replaceChildren());
    layers.push(this);
  }

  async render(options) {
    this.options = options;
    const { div, annotationStorage } = this.params;
    for (const { id, fieldName } of options.annotations) {
      const input = document.createElement("input");
      input.setAttribute("aria-label", fieldName);
      input.value = annotationStorage.getValue(id, { value: "" }).value;
      input.addEventListener("input", () => annotationStorage.setValue(id, { value: input.value }));
      div.append(input);
    }
  }
}

vi.mock("../src/pdfjs.js", () => ({
  loadDocument: vi.fn(),
  renderTextLayer: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn(), textDivs: [] })),
  getPdfjs: vi.fn(async () => ({
    AnnotationLayer: FakeAnnotationLayer,
    AnnotationMode: { ENABLE_FORMS: 2 },
    AnnotationType: { WIDGET },
  })),
}));

vi.mock("../src/forms/index.jsx", async (importOriginal) => {
  formCode.loads += 1;
  return importOriginal();
});

vi.mock("../src/forms/save.js", () => ({
  fillCopy: vi.fn(async () => new Uint8Array([37, 80, 68, 70])),
}));

// Records each time HarfBuzz and the Hindi font are loaded, and from where.
vi.mock("../src/forms/shaper.js", async (importOriginal) => {
  const original = await importOriginal();
  return {
    ...original,
    loadHindiShaper(url) {
      shaperLoads.push(url);
      return original.loadHindiShaper(url);
    },
  };
});

// Read from the viewer folder, where the tests run: in jsdom, import.meta.url
// isn't a file URL.
const hindiFiles = {
  "harfbuzz.wasm": readFileSync("node_modules/harfbuzzjs/dist/harfbuzz.wasm"),
  "NotoSansDevanagari-Regular.ttf": readFileSync("assets/hindi/NotoSansDevanagari-Regular.ttf"),
};

// A fetch that serves the Hindi files, or fails with status.
function serveHindi(status = 200) {
  const fetch = vi.fn(async (url) => {
    const file = hindiFiles[url.split("/").pop()];
    return {
      ok: status === 200 && Boolean(file),
      status,
      arrayBuffer: async () =>
        file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength),
    };
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

class FakeStorage {
  values = new Map();
  getValue(id, fallback) {
    return this.values.get(id) ?? fallback;
  }
  getRawValue(id) {
    return this.values.get(id);
  }
  setValue(id, value) {
    this.values.set(id, { ...this.values.get(id), ...value });
  }
  remove(id) {
    this.values.delete(id);
  }
  get serializable() {
    return { map: this.values.size ? new Map(this.values) : null };
  }
}

// PDF.js's viewport for an unrotated 600 x 800 page: y goes up in PDF points
// and down on screen.
function viewportAt(scale) {
  return {
    width: 600 * scale,
    height: 800 * scale,
    convertToViewportPoint: (x, y) => [x * scale, (800 - y) * scale],
    convertToPdfPoint: (left, top) => [left / scale, 800 - top / scale],
    clone: () => viewportAt(scale),
  };
}

// A form with one text field on each page.
function fakeForm(pageCount = 1, info = { IsAcroFormPresent: true }) {
  const pages = Array.from({ length: pageCount }, (_, i) => {
    return {
      getViewport: ({ scale }) => viewportAt(scale),
      render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
      getTextContent: vi.fn(async () => ({ items: [] })),
      getAnnotations: vi.fn(async () => [
        { id: `${10 + i}R`, annotationType: WIDGET, fieldName: `Name ${i + 1}` },
        { id: `${90 + i}R`, annotationType: 2, fieldName: "a link" },
      ]),
    };
  });
  return {
    numPages: pages.length,
    pages,
    annotationStorage: new FakeStorage(),
    getPage: vi.fn(async (number) => pages[number - 1]),
    getMetadata: vi.fn(async () => ({ info, metadata: null })),
    getFieldObjects: vi.fn(
      async () =>
        new Map(pages.map((_, i) => [`Name ${i + 1}`, [{ id: `${10 + i}R`, type: "text" }]])),
    ),
    getData: vi.fn(async () => new Uint8Array([1, 2, 3])),
  };
}

let pdf;

beforeEach(() => {
  // What one test fills in would otherwise come back in the next.
  sessionStorage.clear();
  formCode.loads = 0;
  layers.length = 0;
  pdf = fakeForm();
  loadDocument.mockReset();
  loadDocument.mockImplementation(() => loadingTask(pdf));
  fillCopy.mockClear();
  shaperLoads.length = 0;
  setHindiAssetsUrl(undefined);
  URL.createObjectURL = vi.fn(() => "blob:filled");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("PdfViewer without fillable", () => {
  it("doesn't load the form code or show fields", async () => {
    render(<PdfViewer url="/form.pdf" />);
    await screen.findByRole("textbox", { name: "Page", description: "Page 1 of 1" });
    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());

    expect(loadDocument).toHaveBeenCalledWith("/form.pdf", { onProgress: expect.any(Function) });
    expect(formCode.loads).toBe(0);
    expect(document.querySelector(".ptk-fields")).toBeNull();
    expect(pdf.pages[0].render.mock.calls[0][0]).not.toHaveProperty("annotationMode");
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("href", "/form.pdf");
  });

  it("never shows fields in thumbnails", async () => {
    render(<PdfThumbnail url="/form.pdf" width={120} />);
    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());

    expect(formCode.loads).toBe(0);
    expect(document.querySelector(".ptk-fields")).toBeNull();
  });

  // PdfCompare hands its viewers the documents it has loaded, for viewing.
  it("never fills in a document it's handed, even with fillable", async () => {
    const handed = { pdf, error: null, progress: null, retry: vi.fn() };
    render(<PdfViewer url="/form.pdf" document={handed} fillable />);
    await screen.findByRole("textbox", { name: "Page", description: "Page 1 of 1" });
    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());

    expect(loadDocument).not.toHaveBeenCalled();
    expect(formCode.loads).toBe(0);
    expect(document.querySelector(".ptk-fields")).toBeNull();
    expect(screen.queryByRole("button", { name: /fill in/i })).toBeNull();
  });
});

describe("PdfViewer with fillable", () => {
  it("shows the fields with scripts off, and leaves them off the page canvas", async () => {
    render(<PdfViewer url="/form.pdf" fillable />);

    expect(await screen.findByRole("textbox", { name: "Name 1" })).toBeInTheDocument();
    expect(loadDocument).toHaveBeenCalledWith(
      "/form.pdf",
      expect.objectContaining({ fillable: true, onProgress: expect.any(Function) }),
    );
    expect(formCode.loads).toBe(1);

    const [layer] = layers;
    expect(layer.params.annotationStorage).toBe(pdf.annotationStorage);
    expect(layer.options).toMatchObject({ renderForms: true, enableScripting: false });
    expect(layer.options.fieldObjects).toBeInstanceOf(Map);
    // Only form fields: the link isn't shown.
    expect(layer.options.annotations.map((a) => a.id)).toEqual(["10R"]);

    const drawn = pdf.pages[0].render.mock.calls[0][0];
    expect(drawn.annotationMode).toBe(2);
    expect(drawn.annotationCanvasMap).toBeInstanceOf(Map);
  });

  it("keeps typed values when zooming, and moves the redrawn check boxes in", async () => {
    const user = userEvent.setup();
    render(<PdfViewer url="/form.pdf" fillable />);
    const field = await screen.findByRole("textbox", { name: "Name 1" });

    await user.type(field, "Ravi");
    await user.click(screen.getByRole("button", { name: "Zoom in" }));

    await waitFor(() => expect(layers[0].update).toHaveBeenCalled());
    await waitFor(() => expect(layers[0].refreshCanvases).toHaveBeenCalled());
    expect(layers).toHaveLength(1);
    expect(screen.getByRole("textbox", { name: "Name 1" })).toHaveValue("Ravi");
    expect(pdf.annotationStorage.getValue("10R").value).toBe("Ravi");
  });

  it("keeps typed values when a page is scrolled away and back", async () => {
    const user = userEvent.setup();
    pdf = fakeForm(20);
    render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "Ravi");

    // The page with focus stays loaded, so the reader moves on to page 16.
    const scroller = document.querySelector(".ptk-scroll");
    fireEvent.scroll(scroller, { target: { scrollTop: 15 * 812 } });
    await user.click(await screen.findByRole("textbox", { name: "Name 16" }));
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Name 1" })).toBeNull());

    fireEvent.scroll(scroller, { target: { scrollTop: 0 } });
    expect(await screen.findByRole("textbox", { name: "Name 1" })).toHaveValue("Ravi");
  });

  it("downloads a filled copy through a blob URL it revokes straight away", async () => {
    const user = userEvent.setup();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<PdfViewer url="/files/hostel-form.pdf?v=2" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "Ravi");

    await user.click(screen.getByRole("button", { name: "Download" }));

    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:filled"));
    expect(fillCopy).toHaveBeenCalledWith(
      new Uint8Array([1, 2, 3]),
      new Map([["10R", { value: "Ravi" }]]),
      [],
      { getShaper: expect.any(Function) },
    );
    expect(click).toHaveBeenCalledTimes(1);
    const link = click.mock.contexts[0];
    expect(link.href).toBe("blob:filled");
    expect(link.download).toBe("hostel-form.pdf");
    expect(link.isConnected).toBe(false);
  });

  it("names the copy after the fileName prop", async () => {
    const user = userEvent.setup();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<PdfViewer url="/form.pdf" fileName="Hostel form" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(screen.getByRole("button", { name: "Download" }));

    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(click.mock.contexts[0].download).toBe("Hostel form.pdf");
  });

  it("warns before saving a signed PDF", async () => {
    const user = userEvent.setup();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    pdf = fakeForm(1, { IsAcroFormPresent: true, IsSignaturesPresent: true });
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(screen.getByRole("alert")).toHaveTextContent("digitally signed");
    expect(fillCopy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alert")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("button", { name: "Download anyway" }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why a copy couldn't be saved", async () => {
    const user = userEvent.setup();
    const problem = new Error("This PDF is protected, so a filled-in copy can't be saved here.");
    problem.name = "FormSaveError";
    fillCopy.mockRejectedValueOnce(problem);
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(screen.getByRole("button", { name: "Download" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Couldn't save a filled-in copy. This PDF is protected",
    );
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("offers to try again when saving fails for a reason that may pass", async () => {
    const user = userEvent.setup();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.spyOn(console, "error").mockImplementation(() => {});
    fillCopy.mockRejectedValueOnce(new TypeError("Failed to fetch dynamically imported module"));
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't save a filled-in copy.");
    await user.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(fillCopy).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("doesn't offer to try again when the file itself can't be saved", async () => {
    const user = userEvent.setup();
    const problem = new Error("This PDF is protected, so a filled-in copy can't be saved here.");
    problem.name = "FormSaveError";
    fillCopy.mockRejectedValueOnce(problem);
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(screen.getByRole("button", { name: "Download" }));

    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("has fields for a screen reader to read on to, on pages that aren't drawn yet", async () => {
    pdf = fakeForm(20);
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    // Like the pages' text, fields are loaded a few pages past the ones on screen.
    expect(await screen.findByRole("textbox", { name: "Name 4" })).toBeInTheDocument();
    expect(pdf.pages[3].render).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox", { name: "Name 12" })).toBeNull();
  });

  it("explains that XFA forms can't be filled in, and downloads the file as it is", async () => {
    pdf = fakeForm(1, { IsXFAPresent: true, IsAcroFormPresent: false });
    render(<PdfViewer url="/xfa.pdf" fillable />);

    expect(await screen.findByText(/made with XFA/)).toHaveAttribute("role", "status");
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("href", "/xfa.pdf");
    expect(document.querySelector(".ptk-fields")).toBeNull();
  });

  // In a viewer 560px wide, where a plain toolbar fits with its labels, Fill
  // in's label doesn't, so Fill in and Download are icons with their names.
  it("shows Fill in and Download as icons sooner than a plain toolbar would", async () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(560);
    const { unmount } = render(<PdfViewer url="/form.pdf" title="Hostel form" />);
    await screen.findByText("Hostel form");
    expect(document.querySelector(".ptk-toolbar")).not.toHaveClass("ptk-toolbar-compact");
    unmount();

    render(<PdfViewer url="/form.pdf" title="Hostel form" fillable />);
    const fillIn = await screen.findByRole("button", { name: "Fill in" });
    expect(document.querySelector(".ptk-toolbar")).toHaveClass("ptk-toolbar-compact");
    expect(fillIn).toHaveTextContent("");
    expect(screen.getByRole("button", { name: "Download" })).toHaveTextContent("");
  });
});

// The page's layer for added text and ticks, which takes clicks in Fill in mode.
function fillLayer(number = 1) {
  return document.querySelector(`[data-page="${number}"] .ptk-fill-layer`);
}

// Where an added item is drawn, in pixels from the page's top-left corner.
function position(element) {
  const box = element.closest(".ptk-added");
  return { left: parseFloat(box.style.left), top: parseFloat(box.style.top) };
}

async function startFilling(user, props = {}) {
  render(<PdfViewer url="/form.pdf" fillable {...props} />);
  await screen.findByRole("textbox", { name: "Name 1" });
  await user.click(screen.getByRole("button", { name: "Fill in" }));
}

describe("Fill in mode", () => {
  it("is only offered with fillable", async () => {
    render(<PdfViewer url="/form.pdf" />);
    await screen.findByRole("textbox", { name: "Page", description: "Page 1 of 1" });
    expect(screen.queryByRole("button", { name: "Fill in" })).toBeNull();
  });

  it("adds text where the page is clicked, ready to type", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    expect(screen.getByRole("button", { name: "Fill in" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Text" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    const box = await screen.findByRole("textbox", { name: "Text on page 1" });
    await waitFor(() => expect(box).toHaveFocus());
    await user.keyboard("Ravi Kumar");

    expect(box).toHaveValue("Ravi Kumar");
    // The text starts where the click was: 3px of padding and border in, and
    // its baseline on the click.
    expect(position(box)).toEqual({ left: 97, top: 200 - 0.9 * 12 - 1 });
  });

  it("keeps added text on the same spot of the page when zooming", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");

    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    const scale = parseInt(document.querySelector(".ptk-zoom").textContent, 10) / 100;
    expect(scale).toBeGreaterThan(1);

    const box = screen.getByRole("textbox", { name: "Text on page 1" });
    expect(position(box).left).toBeCloseTo(100 * scale - 3, 6);
    expect(position(box).top).toBeCloseTo((200 - 0.9 * 12) * scale - 1, 6);
  });

  it("adds a tick centred on the click, nudges it with the arrow keys and removes it with Delete", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    await user.click(screen.getByRole("button", { name: "Tick" }));

    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    const tick = await screen.findByRole("button", { name: /^Tick\./ });
    await waitFor(() => expect(tick).toHaveFocus());
    expect(position(tick)).toEqual({ left: 93, top: 193 });

    await user.keyboard("{ArrowRight}{ArrowRight}{ArrowUp}");
    expect(position(tick)).toEqual({ left: 95, top: 192 });
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    expect(position(tick)).toEqual({ left: 95, top: 202 });

    await user.keyboard("{Delete}");
    expect(screen.queryByRole("button", { name: /^Tick\./ })).toBeNull();
    expect(fillLayer()).toHaveFocus();
  });

  it("moves text by dragging its handle", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");
    const box = screen.getByRole("textbox", { name: "Text on page 1" });
    const handle = screen.getByRole("button", { name: /^Move text/ });
    const before = position(box);

    fireEvent.pointerDown(handle, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 40, clientY: 30, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 60, clientY: 15, pointerId: 1 });
    fireEvent.pointerUp(handle, { clientX: 60, clientY: 15, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 90, clientY: 90, pointerId: 1 });

    expect(position(box)).toEqual({ left: before.left + 50, top: before.top + 5 });
    expect(handle).toHaveStyle({ touchAction: "none" });
  });

  it("drags text with one finger, and puts it back when a second comes down to pinch", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");
    const box = screen.getByRole("textbox", { name: "Text on page 1" });
    const handle = screen.getByRole("button", { name: /^Move text/ });
    const before = position(box);
    const finger = (pointerId, clientX, clientY) => ({
      button: 0,
      pointerType: "touch",
      pointerId,
      clientX,
      clientY,
    });

    fireEvent.pointerDown(handle, finger(1, 10, 10));
    fireEvent.pointerMove(handle, finger(1, 40, 30));
    expect(position(box)).toEqual({ left: before.left + 30, top: before.top + 20 });

    // A second finger, elsewhere on the page, starts a pinch. Both fingers
    // then move the same way, so the zoom stays as it was and only the drag
    // could move the text.
    fireEvent.pointerDown(fillLayer(), finger(2, 200, 300));
    expect(position(box)).toEqual(before);
    fireEvent.pointerMove(handle, finger(1, 80, 60));
    fireEvent.pointerMove(fillLayer(), finger(2, 240, 330));
    fireEvent.pointerUp(handle, finger(1, 80, 60));
    fireEvent.pointerUp(fillLayer(), finger(2, 240, 330));
    expect(position(box)).toEqual(before);
    expect(screen.getAllByRole("textbox", { name: "Text on page 1" })).toHaveLength(1);

    // One finger drags again afterwards.
    fireEvent.pointerDown(handle, finger(3, 10, 10));
    fireEvent.pointerMove(handle, finger(3, 25, 18));
    fireEvent.pointerUp(handle, finger(3, 25, 18));
    expect(position(box)).toEqual({ left: before.left + 15, top: before.top + 8 });
  });

  it("removes text with ×, and drops boxes left empty", async () => {
    const user = userEvent.setup();
    await startFilling(user);

    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");
    await user.click(screen.getByRole("button", { name: "Remove text" }));
    expect(screen.queryByRole("textbox", { name: "Text on page 1" })).toBeNull();

    fireEvent.click(fillLayer(), { clientX: 100, clientY: 300 });
    const empty = await screen.findByRole("textbox", { name: "Text on page 1" });
    await waitFor(() => expect(empty).toHaveFocus());
    await user.click(screen.getByRole("textbox", { name: "Name 1" }));
    expect(screen.queryByRole("textbox", { name: "Text on page 1" })).toBeNull();
  });

  it("moves between added items with Tab", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");
    await user.click(screen.getByRole("button", { name: "Tick" }));
    fireEvent.click(fillLayer(), { clientX: 300, clientY: 400 });
    await waitFor(() => expect(screen.getByRole("button", { name: /^Tick\./ })).toHaveFocus());

    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: "Remove text" })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole("textbox", { name: "Text on page 1" })).toHaveFocus();
  });

  it("reaches a page's added items, then its fields, with Tab", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");

    fillLayer().focus();
    await user.tab();
    expect(screen.getByRole("button", { name: /^Move text/ })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Text on page 1" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "Remove text" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Name 1" })).toHaveFocus();
  });

  it("only makes loaded pages a Tab stop", async () => {
    const user = userEvent.setup();
    pdf = fakeForm(20);
    await startFilling(user);
    await screen.findByRole("textbox", { name: "Name 4" });

    expect(fillLayer(1)).toHaveAttribute("tabindex", "0");
    expect(fillLayer(1)).toHaveAccessibleName("Press Enter to add text to this page.");
    expect(fillLayer(4)).toHaveAttribute("tabindex", "0");
    expect(fillLayer(12)).not.toHaveAttribute("tabindex");
  });

  it("adds an item from the keyboard with Enter on the page", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fillLayer().focus();

    await user.keyboard("{Enter}");
    const box = await screen.findByRole("textbox", { name: "Text on page 1" });
    await waitFor(() => expect(box).toHaveFocus());
    expect(position(box)).toEqual({ left: 300 - 3, top: 400 - 0.9 * 12 - 1 });
  });

  it("shows added text as plain text outside Fill in mode, and clicks add nothing", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");

    await user.click(screen.getByRole("button", { name: "Fill in" }));
    expect(screen.queryByRole("textbox", { name: "Text on page 1" })).toBeNull();
    expect(fillLayer()).toHaveTextContent("Ravi");

    fireEvent.click(fillLayer(), { clientX: 300, clientY: 300 });
    expect(document.querySelectorAll(".ptk-added")).toHaveLength(1);
  });

  it("keeps added items when their page is scrolled away and back", async () => {
    const user = userEvent.setup();
    pdf = fakeForm(20);
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");

    const scroller = document.querySelector(".ptk-scroll");
    fireEvent.scroll(scroller, { target: { scrollTop: 15 * 812 } });
    await user.click(await screen.findByRole("textbox", { name: "Name 16" }));
    await waitFor(() => expect(fillLayer(1).querySelector(".ptk-added")).toBeNull());
    fireEvent.scroll(scroller, { target: { scrollTop: 0 } });

    expect(await screen.findByRole("textbox", { name: "Text on page 1" })).toHaveValue("Ravi");
  });

  it("saves the added text and ticks in the copy", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Ravi");
    await user.click(screen.getByRole("button", { name: "Tick" }));
    fireEvent.click(fillLayer(), { clientX: 300, clientY: 400 });

    await user.click(screen.getByRole("button", { name: "Download" }));

    await waitFor(() => expect(fillCopy).toHaveBeenCalled());
    expect(fillCopy.mock.calls[0][2]).toEqual([
      expect.objectContaining({ page: 1, type: "text", text: "Ravi", x: 100, y: 600, size: 12 }),
      expect.objectContaining({ page: 1, type: "tick", x: 293, y: 407, size: 14 }),
    ]);
  });
});

describe("Keyboard shortcuts", () => {
  // Every shortcut: next page, last page, first page, zoom in (+ and =) and out.
  const SHORTCUTS = "{ArrowRight}{PageDown}{End}{Home}{PageUp}{ArrowLeft}+=-";
  const expectPage = (label) =>
    expect(screen.getByRole("textbox", { name: "Page" })).toHaveAccessibleDescription(label);
  const zoom = () => document.querySelector(".ptk-zoom").textContent;
  const pages = () => screen.getByRole("region", { name: "Pages" });

  beforeEach(() => {
    pdf = fakeForm(3);
    // Page 1 also has a fee the form would work out, which the reader types.
    const first = pdf.pages[0];
    const fields = first.getAnnotations.getMockImplementation();
    first.getAnnotations.mockImplementation(async () => [
      ...(await fields()),
      {
        id: "30R",
        annotationType: WIDGET,
        fieldName: "Total fee",
        fieldType: "Tx",
        actions: { Calculate: ["AFSimple_Calculate"] },
      },
    ]);
  });

  it("don't fire while typing in a field, the fee field, added text or the Clear question", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    const zoomed = zoom();

    // Clicking a field keeps focus in it, so what's typed goes there.
    const name = screen.getByRole("textbox", { name: "Name 1" });
    await user.click(name);
    expect(name).toHaveFocus();
    await user.keyboard(`Ravi-Kumar${SHORTCUTS}`);
    // Home took the caret to the start, so +, = and - went in there.
    expect(name).toHaveValue("+=-Ravi-Kumar");

    const fee = screen.getByRole("textbox", { name: "Total fee" });
    await user.click(fee);
    expect(fee).toHaveFocus();
    await user.keyboard(`1500+250=1750-0${SHORTCUTS}`);
    expect(fee).toHaveValue("+=-1500+250=1750-0");

    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    const box = await screen.findByRole("textbox", { name: "Text on page 1" });
    await waitFor(() => expect(box).toHaveFocus());
    await user.keyboard(`A-1${SHORTCUTS}`);
    expect(box).toHaveValue("+=-A-1");

    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.keyboard(SHORTCUTS);
    expect(footer()).toHaveTextContent("Clear everything you've typed and added?");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expectPage("Page 1 of 3");
    expect(zoom()).toBe(zoomed);
  });

  it("leave the arrow keys to an added tick or text being moved", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    await user.click(screen.getByRole("button", { name: "Tick" }));
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    const tick = await screen.findByRole("button", { name: /^Tick\./ });
    await waitFor(() => expect(tick).toHaveFocus());

    await user.keyboard("{ArrowRight}{ArrowRight}");
    expect(position(tick)).toEqual({ left: 95, top: 193 });
    await user.keyboard("{ArrowLeft}");
    expect(position(tick)).toEqual({ left: 94, top: 193 });
    expectPage("Page 1 of 3");
  });

  it("still work in Fill in mode with no field focused", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    const zoomed = zoom();

    pages().focus();
    await user.keyboard("{ArrowRight}");
    expectPage("Page 2 of 3");
    await user.keyboard("{End}");
    expectPage("Page 3 of 3");
    await user.keyboard("{Home}");
    expectPage("Page 1 of 3");
    await user.keyboard("+");
    expect(zoom()).not.toBe(zoomed);
    await user.keyboard("-");
    expect(zoom()).toBe(zoomed);

    // On the page itself, where Enter adds text.
    fillLayer(1).focus();
    await user.keyboard("{PageDown}");
    expectPage("Page 2 of 3");
    expect(screen.queryByRole("textbox", { name: /^Text on page/ })).toBeNull();
  });

  it("work after clicking a page outside Fill in mode", async () => {
    const user = userEvent.setup();
    render(<PdfViewer url="/form.pdf" fillable />);
    await screen.findByRole("textbox", { name: "Name 1" });

    await user.click(fillLayer(1));
    expect(pages()).toContainElement(document.activeElement);
    await user.keyboard("{ArrowRight}");
    expectPage("Page 2 of 3");
  });
});

describe("Hindi", () => {
  it("says the Hindi font isn't set up as soon as Hindi is typed without it", async () => {
    const user = userEvent.setup();
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const fetch = serveHindi();
    render(<PdfViewer url="/form.pdf" fillable />);
    const field = await screen.findByRole("textbox", { name: "Name 1" });

    await user.type(field, "Ravi");
    expect(screen.queryByRole("alert")).toBeNull();
    await user.type(field, " रवि");

    expect(await screen.findByRole("alert")).toHaveTextContent(MISSING_HINDI_MESSAGE);
    // Once, like the message for a missing PDF.js worker.
    expect(error).toHaveBeenCalledTimes(1);
    expect(error).toHaveBeenCalledWith(MISSING_HINDI_MESSAGE);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("says so for ₹ in added text too", async () => {
    const user = userEvent.setup();
    vi.spyOn(console, "error").mockImplementation(() => {});
    await startFilling(user);
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("₹500");

    expect(await screen.findByRole("alert")).toHaveTextContent(MISSING_HINDI_MESSAGE);
  });

  it("downloads nothing for Hindi until some is typed, then the two files once", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    setHindiAssetsUrl("/static/hindi");
    const fetch = serveHindi();
    await startFilling(user);
    const field = screen.getByRole("textbox", { name: "Name 1" });
    await user.type(field, "Ravi Kumar");
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Hostel 4");
    await user.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(fillCopy).toHaveBeenCalled());

    expect(fetch).not.toHaveBeenCalled();
    expect(shaperLoads).toEqual([]);

    await user.type(field, " रवि");
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      "/static/hindi/harfbuzz.wasm",
      "/static/hindi/NotoSansDevanagari-Regular.ttf",
    ]);
    expect(shaperLoads).toEqual(["/static/hindi"]);

    await user.type(field, " कुमार");
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("gives the save HarfBuzz and the font", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    setHindiAssetsUrl("/static/hindi/");
    serveHindi();
    render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "रवि");

    await user.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(fillCopy).toHaveBeenCalled());

    const shaper = await fillCopy.mock.calls[0][3].getShaper();
    expect(shaper.shape("रवि").map((cluster) => cluster.text)).toEqual(["र", "वि"]);
    expect(shaperLoads).toEqual(["/static/hindi/"]);
  });

  it("offers to try again when the Hindi font couldn't be loaded", async () => {
    const user = userEvent.setup();
    vi.spyOn(console, "error").mockImplementation(() => {});
    setHindiAssetsUrl("/static/hindi/");
    const fetch = serveHindi(404);
    render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "रवि");

    expect(await screen.findByRole("alert")).toHaveTextContent("The Hindi font couldn't be loaded");
    const tries = fetch.mock.calls.length;
    serveHindi();
    await user.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(shaperLoads).toHaveLength(2);
    expect(tries).toBe(2);
  });
});

// Everything forms have kept in this tab's sessionStorage, as one string.
function keptInTab() {
  return Object.keys(sessionStorage)
    .filter((key) => key.startsWith("pdf-toolkit-form:"))
    .map((key) => `${key}=${sessionStorage.getItem(key)}`)
    .join("\n");
}

// The key the form for /form.pdf is kept under, found by filling it in.
async function keyForForm(user) {
  const { unmount } = render(<PdfViewer url="/form.pdf" fillable />);
  await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "x");
  await waitFor(() => expect(keptInTab()).not.toBe(""));
  unmount();
  pdf = fakeForm();
  const key = Object.keys(sessionStorage).find((name) => name.startsWith("pdf-toolkit-form:"));
  return { key, record: JSON.parse(sessionStorage.getItem(key)) };
}

// The viewer opened again on a fresh copy of the document, as after a reload.
async function reload(unmount, fingerprints) {
  unmount();
  pdf = fakeForm();
  if (fingerprints) pdf.fingerprints = fingerprints;
  render(<PdfViewer url="/form.pdf" fillable />);
  return screen.findByRole("textbox", { name: "Name 1" });
}

function footer() {
  return screen.getByRole("group", { name: "What you fill in" });
}

describe("Keeping what's filled in", () => {
  it("keeps fields and added text in the tab, and brings them back after a reload", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "Ravi");
    await user.click(screen.getByRole("button", { name: "Fill in" }));
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Kumar");

    expect(footer()).toHaveTextContent(
      "What you fill in is kept in this tab until you close it. It's never sent anywhere.",
    );
    await waitFor(() => expect(keptInTab()).toContain("Kumar"));
    expect(keptInTab()).toContain("Ravi");
    expect(localStorage).toHaveLength(0);

    expect(await reload(unmount)).toHaveValue("Ravi");
    expect(screen.getByText("Kumar")).toBeInTheDocument();
    expect(fillLayer().querySelector(".ptk-added-text")).toHaveStyle({ left: "97px" });
  });

  it("brings nothing back for a changed file at the same address", async () => {
    const user = userEvent.setup();
    pdf.fingerprints = ["first", null];
    const { unmount } = render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "Ravi");
    await waitFor(() => expect(keptInTab()).toContain("Ravi"));

    expect(await reload(unmount, ["second", null])).toHaveValue("");
  });

  it("keeps nothing with Don't keep on this computer, until it's turned off", async () => {
    const user = userEvent.setup();
    sessionStorage.setItem("pdf-toolkit-form:another-form", "{}");
    sessionStorage.setItem("the-app's-own", "stays");
    const { unmount } = render(<PdfViewer url="/form.pdf" fillable />);
    const field = await screen.findByRole("textbox", { name: "Name 1" });
    await user.type(field, "Ravi");
    await waitFor(() => expect(keptInTab()).toContain("Ravi"));

    await user.click(screen.getByRole("checkbox", { name: "Don't keep on this computer" }));
    // Every form kept in the tab goes, and only the choice itself is stored.
    expect(keptInTab()).toBe("pdf-toolkit-form:dont-keep=1");
    expect(sessionStorage.getItem("the-app's-own")).toBe("stays");
    expect(footer()).toHaveTextContent(
      "What you fill in is only kept until this page is closed or reloaded.",
    );
    await user.type(field, " Kumar");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(keptInTab()).toBe("pdf-toolkit-form:dont-keep=1");

    const after = await reload(unmount);
    expect(after).toHaveValue("");
    const dontKeep = screen.getByRole("checkbox", { name: "Don't keep on this computer" });
    expect(dontKeep).toBeChecked();

    await user.type(after, "Asha");
    await user.click(dontKeep);
    expect(keptInTab()).toContain("Asha");
    expect(keptInTab()).not.toContain("dont-keep");
  });

  it("asks before Clear, then forgets everything typed and added, here and in the tab", async () => {
    const user = userEvent.setup();
    await startFilling(user);
    await user.type(screen.getByRole("textbox", { name: "Name 1" }), "Ravi");
    fireEvent.click(fillLayer(), { clientX: 100, clientY: 200 });
    await user.keyboard("Kumar");
    await waitFor(() => expect(keptInTab()).toContain("Kumar"));

    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(footer()).toHaveTextContent("Clear everything you've typed and added?");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Clear" })).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "Text on page 1" })).toHaveValue("Kumar");

    const draws = pdf.pages[0].render.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "Clear" }));
    await user.click(screen.getByRole("button", { name: "Clear" }));

    expect(screen.queryByRole("textbox", { name: "Text on page 1" })).toBeNull();
    expect(keptInTab()).toBe("");
    expect(pdf.annotationStorage.values.size).toBe(0);
    // The fields are made again from the file, and the page drawn again for them.
    await waitFor(() => expect(layers).toHaveLength(2));
    expect(screen.getByRole("textbox", { name: "Name 1" })).toHaveValue("");
    await waitFor(() => expect(pdf.pages[0].render.mock.calls.length).toBe(draws + 1));
    // PDF.js's layer takes the new drawings from the map once it's drawn.
    expect(layers[1].params.annotationCanvasMap).toBe(
      pdf.pages[0].render.mock.calls[draws][0].annotationCanvasMap,
    );
    expect(screen.getByRole("button", { name: "Clear" })).toHaveFocus();
    expect(within(footer()).getByRole("status")).toHaveTextContent(
      "Cleared everything you'd typed and added.",
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(keptInTab()).toBe("");
  });

  it("fills in as usual when the browser blocks storage", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const own = Object.getOwnPropertyDescriptor(window, "sessionStorage");
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new DOMException("The operation is insecure.", "SecurityError");
      },
    });
    try {
      render(<PdfViewer url="/form.pdf" fillable />);
      const field = await screen.findByRole("textbox", { name: "Name 1" });
      expect(footer()).toHaveTextContent(
        "This browser won't keep what you fill in, so reloading the page loses it.",
      );
      expect(screen.queryByRole("checkbox", { name: "Don't keep on this computer" })).toBeNull();

      await user.type(field, "Ravi");
      await user.click(screen.getByRole("button", { name: "Download" }));
      await waitFor(() => expect(fillCopy).toHaveBeenCalled());
      expect(fillCopy.mock.calls[0][1].get("10R").value).toBe("Ravi");
      await user.click(screen.getByRole("button", { name: "Clear" }));
      await user.click(screen.getByRole("button", { name: "Clear" }));
      expect(screen.getByRole("textbox", { name: "Name 1" })).toHaveValue("");
    } finally {
      if (own) Object.defineProperty(window, "sessionStorage", own);
      else delete window.sessionStorage;
    }
  });

  it("carries on when the browser won't store any more, and says reloading loses it", async () => {
    const user = userEvent.setup();
    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("The quota has been exceeded.", "QuotaExceededError");
    });
    render(<PdfViewer url="/form.pdf" fillable />);
    const field = await screen.findByRole("textbox", { name: "Name 1" });
    await user.type(field, "Ravi");

    await waitFor(() =>
      expect(footer()).toHaveTextContent("This browser won't keep what you fill in"),
    );
    expect(field).toHaveValue("Ravi");

    setItem.mockRestore();
    await user.type(field, " Kumar");
    await waitFor(() => expect(footer()).toHaveTextContent("kept in this tab until you close it"));
    expect(keptInTab()).toContain("Ravi Kumar");
  });

  it("opens as usual with an entry that isn't JSON", async () => {
    const user = userEvent.setup();
    const { key } = await keyForForm(user);
    sessionStorage.setItem(key, "{not json");

    render(<PdfViewer url="/form.pdf" fillable />);
    expect(await screen.findByRole("textbox", { name: "Name 1" })).toHaveValue("");
  });

  it("brings back only what fits the form from an edited entry", async () => {
    const user = userEvent.setup();
    const { key, record } = await keyForForm(user);
    const tick = { page: 1, type: "tick", x: 50, y: 60, size: 14 };
    sessionStorage.setItem(
      key,
      JSON.stringify({
        ...record,
        values: [
          ["10R", "Ravi"],
          ["99R", "not a field"],
          ["10R", 42],
          "10R",
          ["__proto__", { polluted: true }],
        ],
        items: [
          tick,
          { ...tick, page: 2 },
          { ...tick, page: 0 },
          { ...tick, x: null },
          { ...tick, x: 1e9 },
          { ...tick, size: -1 },
          { ...tick, type: "script" },
          { page: 1, type: "text", x: 50, y: 60, size: 12, text: 7 },
          { page: 1, type: "text", x: 50, y: 60, size: 12, text: "   " },
          { page: 1, type: "text", x: 50, y: 60, size: 12, text: "<b>bold</b>", onclick: "x" },
          null,
          "text",
        ],
      }),
    );

    render(<PdfViewer url="/form.pdf" fillable />);
    expect(await screen.findByRole("textbox", { name: "Name 1" })).toHaveValue("Ravi");
    expect(fillLayer().querySelectorAll(".ptk-added")).toHaveLength(2);
    expect(screen.getByRole("img", { name: "Tick" })).toBeInTheDocument();
    // Text from storage is only ever shown as text.
    expect(screen.getByText("<b>bold</b>")).toBeInTheDocument();
    expect(document.querySelector(".ptk-fill-layer b")).toBeNull();
    expect({}.polluted).toBeUndefined();
  });

  it("never puts what was typed in the console when a copy can't be saved", async () => {
    const user = userEvent.setup();
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    fillCopy.mockRejectedValueOnce(new Error('WinAnsi cannot encode "ZZTEST-4411"'));
    render(<PdfViewer url="/form.pdf" fillable />);
    await user.type(await screen.findByRole("textbox", { name: "Name 1" }), "ZZTEST-4411");

    await user.click(screen.getByRole("button", { name: "Download" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Something went wrong while writing it.",
    );
    expect(error).toHaveBeenCalled();
    expect(JSON.stringify(error.mock.calls.map((call) => call.map(String)))).not.toContain(
      "ZZTEST",
    );
  });
});
