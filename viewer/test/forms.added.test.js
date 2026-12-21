// @vitest-environment node
// Text and ticks added to a form without fields: kept in PDF points, shown
// through PDF.js's page viewport, and drawn into the saved copy at the same
// place and the right way up, on pages turned every way.

import { degrees, PDFDocument } from "pdf-lib";
import { beforeAll, describe, expect, it } from "vitest";

import { moveOnScreen, newItem, pageRotation, toPdf, toScreen } from "../src/forms/added.js";
import { MISSING_HINDI_MESSAGE } from "../src/forms/errors.js";
import { fillCopy } from "../src/forms/save.js";
import { close, lastTickOnScreen, loadTestShaper, pdfOpener, textOnScreen } from "./readBack.js";

// Portrait, landscape, each rotation, and a page whose box doesn't start at 0, 0.
const PAGES = [
  { name: "portrait", size: [400, 600], rotation: 0 },
  { name: "landscape", size: [600, 400], rotation: 0 },
  { name: "rotated 90", size: [400, 600], rotation: 90 },
  { name: "rotated 180", size: [400, 600], rotation: 180 },
  { name: "rotated 270", size: [400, 600], rotation: 270 },
  { name: "rotated 90, box at 50, 100", size: [400, 600], rotation: 90, box: [50, 100] },
];

const open = pdfOpener();
let flat;
let shaper;

beforeAll(async () => {
  const doc = await PDFDocument.create();
  for (const { size, rotation, box } of PAGES) {
    const page = doc.addPage(size);
    if (box) page.setMediaBox(box[0], box[1], size[0], size[1]);
    page.setRotation(degrees(rotation));
  }
  flat = await doc.save();
  shaper = await loadTestShaper();
});

describe("page rotation", () => {
  it("is read the way PDF.js shows it", () => {
    expect([0, 90, 180, 270, 360, 450, -90, 45, 0.5].map(pageRotation)).toEqual([
      0, 90, 180, 270, 0, 90, 270, 0, 0,
    ]);
  });
});

describe.each(PAGES.map((page, index) => ({ ...page, index })))("on a $name page", (setup) => {
  async function pageOf(bytes) {
    return (await open(bytes)).getPage(setup.index + 1);
  }

  it("keeps a point in the same place on the page at every zoom", async () => {
    const page = await pageOf(flat);
    const big = page.getViewport({ scale: 1.5 });
    const small = page.getViewport({ scale: 0.75 });
    const point = toPdf(big, big.width * 0.3, big.height * 0.4);

    const shown = toScreen(small, point);
    expect(shown.left).toBeCloseTo(small.width * 0.3, 6);
    expect(shown.top).toBeCloseTo(small.height * 0.4, 6);
  });

  it("moves items the way the arrow keys point on screen, and keeps them on the page", async () => {
    const page = await pageOf(flat);
    const viewport = page.getViewport({ scale: 1 });
    const point = toPdf(viewport, 100, 100);

    expect(toScreen(viewport, moveOnScreen(viewport, point, 10, 0))).toEqual({
      left: expect.closeTo(110, 6),
      top: expect.closeTo(100, 6),
    });
    expect(toScreen(viewport, moveOnScreen(viewport, point, 0, -10))).toEqual({
      left: expect.closeTo(100, 6),
      top: expect.closeTo(90, 6),
    });
    expect(toScreen(viewport, moveOnScreen(viewport, point, -500, 5000))).toEqual({
      left: expect.closeTo(0, 6),
      top: expect.closeTo(viewport.height, 6),
    });
  });

  it("saves text where it was on screen, the right way up", async () => {
    const page = await pageOf(flat);
    const viewport = page.getViewport({ scale: 1.25 });
    const at = { left: viewport.width * 0.25, top: viewport.height * 0.6 };
    const item = { ...newItem(viewport, 1.25, setup.index + 1, "text", at.left, at.top) };
    item.text = "Ravi Kumar";

    const copy = await fillCopy(flat, new Map(), [item]);
    const saved = await pageOf(copy);
    const text = await textOnScreen(saved, saved.getViewport({ scale: 1.25 }));
    const { left, top, matrix } = text.find((found) => found.str === "Ravi Kumar");

    // The text starts on the baseline where it was placed, within 1 point.
    expect(close(left, at.left, 1.25)).toBe(true);
    expect(close(top, at.top, 1.25)).toBe(true);
    // Left to right and upright on screen: x grows to the right, and the
    // text's up is the screen's up.
    const size = 12 * 1.25;
    expect(matrix.map((n) => Math.round(n * 100) / 100)).toEqual([size, 0, 0, -size]);
  });

  it("saves Hindi text where it was on screen, the right way up", async () => {
    const page = await pageOf(flat);
    const viewport = page.getViewport({ scale: 1.25 });
    const at = { left: viewport.width * 0.25, top: viewport.height * 0.6 };
    const item = { ...newItem(viewport, 1.25, setup.index + 1, "text", at.left, at.top) };
    item.text = "रवि Kumar";

    const copy = await fillCopy(flat, new Map(), [item], { getShaper: async () => shaper });
    const saved = await pageOf(copy);
    const text = await textOnScreen(saved, saved.getViewport({ scale: 1.25 }));
    const placed = (str) => text.find((found) => found.str === str);

    // The Hindi starts on the baseline where it was placed, within 1 point,
    // and reads upright, left to right.
    const { left, top, matrix } = placed("रवि");
    expect(close(left, at.left, 1.25)).toBe(true);
    expect(close(top, at.top, 1.25)).toBe(true);
    const size = 12 * 1.25;
    expect(matrix.map((n) => Math.round(n * 100) / 100 || 0)).toEqual([size, 0, 0, -size]);
    // "Kumar", in Helvetica, carries on along the same baseline after it.
    const { left: kumarLeft, top: kumarTop } = placed("Kumar");
    expect(close(kumarTop, at.top, 1.25)).toBe(true);
    expect(kumarLeft).toBeGreaterThan(left + size);
  });

  it("saves a tick where it was on screen, the right way up", async () => {
    const page = await pageOf(flat);
    const viewport = page.getViewport({ scale: 1 });
    const at = { left: viewport.width * 0.7, top: viewport.height * 0.2 };
    const item = newItem(viewport, 1, setup.index + 1, "tick", at.left, at.top);

    const copy = await fillCopy(flat, new Map(), [item]);
    const { left, top, right, bottom } = await lastTickOnScreen(await pageOf(copy), viewport);

    // The tick's 16 x 16 box is 14 points wide, centred where it was placed.
    expect(close(left, at.left - 7)).toBe(true);
    expect(close(top, at.top - 7)).toBe(true);
    expect(close(right, at.left + 7)).toBe(true);
    expect(close(bottom, at.top + 7)).toBe(true);
  });
});

describe("added items in the copy", () => {
  it("leaves out empty text", async () => {
    const page = await (await open(flat)).getPage(1);
    const viewport = page.getViewport({ scale: 1 });
    const empty = { ...newItem(viewport, 1, 1, "text", 50, 50), text: "   " };

    const copy = await fillCopy(flat, new Map(), [empty]);
    const { items } = await (await (await open(copy)).getPage(1)).getTextContent();
    expect(items.filter((item) => item.str.trim())).toEqual([]);
  });

  it("isn't saved without Hindi text when the Hindi font can't be had", async () => {
    const page = await (await open(flat)).getPage(1);
    const viewport = page.getViewport({ scale: 1 });
    const hindi = { ...newItem(viewport, 1, 1, "text", 50, 50), text: "रवि" };

    await expect(fillCopy(flat, new Map(), [hindi])).rejects.toThrow(MISSING_HINDI_MESSAGE);
  });
});
