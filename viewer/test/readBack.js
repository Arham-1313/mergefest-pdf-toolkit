// Helpers for the form tests: opening PDFs in PDF.js and reading back what a
// saved copy holds, as values, as drawn text and as positions on screen.

import { readFileSync } from "node:fs";
import { getDocument, OPS, Util } from "pdfjs-dist/legacy/build/pdf.mjs";
import {
  decodePDFRawStream,
  PDFArray,
  PDFDict,
  PDFDocument,
  PDFRawStream,
  PDFStream,
} from "pdf-lib";
import { afterEach, expect } from "vitest";

import { loadShaper } from "../src/forms/shaper.js";

// A file's bytes, by a path from this folder.
export const read = (path) => new Uint8Array(readFileSync(new URL(path, import.meta.url)));

// The shaper, with the wasm and font the viewer ships for Hindi.
export function loadTestShaper() {
  return loadShaper(
    read("../node_modules/harfbuzzjs/dist/harfbuzz.wasm"),
    read("../assets/hindi/NotoSansDevanagari-Regular.ttf"),
  );
}

// Gives a function that opens a PDF in PDF.js. What it opens is closed after
// each test. Call it once, at the top of a test file.
export function pdfOpener() {
  const tasks = [];
  afterEach(async () => {
    await Promise.all(tasks.splice(0).map((task) => task.destroy()));
  });
  return (bytes) => {
    const task = getDocument({ data: bytes.slice(), verbosity: 0 });
    tasks.push(task);
    return task.promise;
  };
}

// The widgets PDF.js finds on every page, as { id, fieldName, buttonValue,
// exportValue, fieldValue, ... }.
export async function readWidgets(bytes) {
  const task = getDocument({ data: bytes.slice(), verbosity: 0 });
  try {
    const pdf = await task.promise;
    const widgets = [];
    for (let number = 1; number <= pdf.numPages; number++) {
      const annotations = await (await pdf.getPage(number)).getAnnotations({ intent: "display" });
      widgets.push(...annotations.filter((a) => a.subtype === "Widget"));
    }
    return widgets;
  } finally {
    await task.destroy();
  }
}

// Every object in the file, as text, with streams decoded: to look for what
// shouldn't be there anywhere, like scripts.
export function textOfEveryObject(doc) {
  const found = [];
  const seen = new Set();
  const walk = (object) => {
    if (object instanceof PDFStream) {
      found.push(object);
      walk(object.dict);
    } else if (object instanceof PDFDict) {
      if (seen.has(object)) return;
      seen.add(object);
      found.push(object);
      for (const [, value] of object.entries()) walk(value);
    } else if (object instanceof PDFArray) {
      for (const item of object.asArray()) walk(item);
    } else if (object) {
      found.push(object);
    }
  };
  for (const [, object] of doc.context.enumerateIndirectObjects()) walk(object);
  return found
    .map((object) =>
      object instanceof PDFRawStream
        ? new TextDecoder("latin1").decode(decodePDFRawStream(object).decode())
        : object.toString(),
    )
    .join("\n");
}

// The lines of text a reader sees on a page, as { text, y } with y the
// baseline: the fields' appearances drawn into the page, as flattening does,
// and read by PDF.js like copying text would.
export async function shownLines(open, bytes, pageNumber = 1) {
  const doc = await PDFDocument.load(bytes);
  doc.getForm().flatten({ updateFieldAppearances: false });
  const page = await (await open(await doc.save())).getPage(pageNumber);
  const lines = [];
  for (const { str, transform } of (await page.getTextContent()).items) {
    const y = Math.round(transform[5]);
    const last = lines[lines.length - 1];
    if (last?.y === y) last.text += str;
    else if (str) lines.push({ text: str, y });
  }
  return lines.map(({ text, y }) => ({ text: text.trim(), y }));
}

export const close = (actual, expected, within = 1) => Math.abs(actual - expected) <= within;

// A point through a PDF matrix. (PDF.js 6's Util.applyTransform changes the
// point in place instead of returning it.)
const apply = ([x, y], [a, b, c, d, e, f]) => [a * x + c * y + e, b * x + d * y + f];

// The page's text as PDF.js reads it, each piece with where it starts on
// screen (on its baseline) and its matrix there, [a, b, c, d]: upright
// left-to-right text at size s has [s, 0, 0, -s].
export async function textOnScreen(page, viewport) {
  const { items } = await page.getTextContent();
  return items.map(({ str, width, transform }) => {
    const [a, b, c, d, left, top] = Util.transform(viewport.transform, transform);
    return { str, width: width * viewport.scale, left, top, matrix: [a, b, c, d] };
  });
}

// Where the last tick drawn on the page is on screen: its 16 x 16 box moved
// to its corner, turned with the page, then scaled with y going down.
export async function lastTickOnScreen(page, viewport) {
  const { fnArray, argsArray } = await page.getOperatorList();
  const moves = fnArray
    .map((fn, i) => (fn === OPS.transform ? argsArray[i] : null))
    .filter(Boolean)
    .slice(-3);
  expect(moves).toHaveLength(3);
  const matrix = moves.reduce((all, next) => Util.transform(all, next));
  const onScreen = (point) => apply(apply(point, matrix), viewport.transform);
  const [left, top] = onScreen([0, 0]);
  const [right, bottom] = onScreen([16, 16]);
  return { left, top, right, bottom };
}
