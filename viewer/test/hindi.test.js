// @vitest-environment node
// PDF.js runs its parser in the test itself here, which it only does outside
// a browser.

import { readFileSync } from "node:fs";
import { getDocument } from "pdfjs-dist/legacy/build/pdf.mjs";
import { decodePDFRawStream, PDFDocument, PDFName } from "pdf-lib";
import { beforeAll, describe, expect, it } from "vitest";
import { createShapedFont, subsetFont } from "../src/forms/hindi.js";
import { loadShaper } from "../src/forms/shaper.js";

const read = (path) => new Uint8Array(readFileSync(new URL(path, import.meta.url)));
const fontBytes = read("../assets/hindi/NotoSansDevanagari-Regular.ttf");
const shapeWasm = read("../node_modules/harfbuzzjs/dist/harfbuzz.wasm");

let shaper;
beforeAll(async () => {
  shaper = await loadShaper(shapeWasm, fontBytes);
});

// Writes each line of text on its own line of one page, and saves the PDF. A
// line can also be a list of [x, text] for boxes side by side.
async function writePdf(lines, size = 26) {
  const doc = await PDFDocument.create();
  const page = doc.addPage([500, 60 + lines.length * size * 2]);
  const font = createShapedFont(doc, shaper);
  lines.forEach((line, i) => {
    const y = page.getHeight() - 50 - i * size * 2;
    const boxes = Array.isArray(line) ? line : [[40, line]];
    for (const [x, text] of boxes) font.draw(page, text, { x, y, size });
  });
  const fontFile = subsetFont(fontBytes, font.glyphIds);
  font.finish(fontFile);
  return { bytes: await doc.save(), fontFile, glyphIds: font.glyphIds };
}

// The text of the first page as PDF.js gives it to search and copying, a line
// at a time.
async function readLines(bytes) {
  const task = getDocument({ data: bytes, verbosity: 0 });
  try {
    const pdf = await task.promise;
    const { items } = await (await pdf.getPage(1)).getTextContent();
    return items
      .map((item) => item.str + (item.hasEOL ? "\n" : ""))
      .join("")
      .split("\n")
      .filter(Boolean);
  } finally {
    await task.destroy();
  }
}

// The page's drawing instructions, as text.
async function contentOf(bytes) {
  const doc = await PDFDocument.load(bytes);
  const contents = doc.getPage(0).node.Contents();
  const streams = contents.asArray ? contents.asArray() : [contents];
  return streams
    .map((ref) => doc.context.lookup(ref))
    .map((stream) => new TextDecoder("latin1").decode(decodePDFRawStream(stream).decode()))
    .join("\n");
}

// What each glyph code stands for, from the font's ToUnicode map.
async function toUnicodeOf(bytes) {
  const doc = await PDFDocument.load(bytes);
  const [fontRef] = doc.getPage(0).node.Resources().lookup(PDFName.of("Font")).values();
  const cmap = doc.context.lookup(fontRef).lookup(PDFName.of("ToUnicode"));
  const text = new TextDecoder("latin1").decode(decodePDFRawStream(cmap).decode());
  const codes = new Map();
  for (const [, code, letters] of text.matchAll(/<([0-9A-F]{4})> <([0-9A-F]+)>/g)) {
    codes.set(code, String.fromCharCode(...letters.match(/.{4}/g).map((h) => parseInt(h, 16))));
  }
  return codes;
}

// How long each glyph's outline is in a TrueType font.
function glyphLengths(font) {
  const data = new DataView(font.buffer, font.byteOffset, font.byteLength);
  const tables = {};
  for (let i = 0; i < data.getUint16(4); i++) {
    const record = 12 + i * 16;
    tables[String.fromCharCode(...font.subarray(record, record + 4))] = data.getUint32(record + 8);
  }
  const longOffsets = data.getInt16(tables.head + 50) === 1;
  const count = data.getUint16(tables.maxp + 4);
  const offset = (gid) =>
    longOffsets ? data.getUint32(tables.loca + gid * 4) : data.getUint16(tables.loca + gid * 2) * 2;
  return Array.from({ length: count }, (_, gid) => offset(gid + 1) - offset(gid));
}

describe("Hindi in a PDF", () => {
  it("shapes कि with the ि drawn first", () => {
    const [cluster] = shaper.shape("कि");
    expect(cluster.text).toBe("कि");
    // The ि comes first, in a form chosen to fit the क, and the क second.
    expect(cluster.glyphs).toHaveLength(2);
    expect(cluster.glyphs[1].gid).toBe(shaper.nominalGlyph("क".codePointAt(0)));
  });

  it("writes क्षत्रिय, श्री and कि so that PDF.js reads them back as typed", async () => {
    const words = ["क्षत्रिय", "श्री", "कि"];
    const { bytes } = await writePdf(words);
    expect(await readLines(bytes)).toEqual(words);
  });

  it("keeps one space between words, and none inside them", async () => {
    const lines = ["नाम: रवि कुमार", "विद्यार्थी ₹500", "हिन्दी में फ़ॉर्म भरें", "त्रि र्क"];
    const { bytes } = await writePdf(lines, 11);
    expect(await readLines(bytes)).toEqual(lines);
  });

  it("reads boxes side by side with one space between them", async () => {
    const { bytes } = await writePdf([
      [
        [40, "राम"],
        [200, "श्याम"],
      ],
    ]);
    expect(await readLines(bytes)).toEqual(["राम श्याम"]);
  });

  it("ends every piece of text with a space outside the words", async () => {
    // Acrobat copies only the ActualText and the text between the spans, so
    // without this the next piece of text joins on to the last word.
    const { bytes } = await writePdf(["क्षत्रिय", "श्री", ["कि", "त्रि"], "नाम: रवि"]);
    const codes = await toUnicodeOf(bytes);
    const blocks = (await contentOf(bytes)).match(/\bBT\b[^]*?\bET\b/g);
    expect(blocks).toHaveLength(5);
    for (const block of blocks) {
      const afterLastWord = block.slice(block.lastIndexOf("EMC"));
      const glyphs = [...afterLastWord.matchAll(/<([0-9A-F]+)>/g)].flatMap(([, hex]) =>
        hex.match(/.{4}/g),
      );
      expect(glyphs.map((code) => codes.get(code)).join("")).toBe(" ");
    }
  });

  it("puts each word in one ActualText span with one TJ", async () => {
    const { bytes } = await writePdf(["हिन्दी में फ़ॉर्म भरें"]);
    const content = await contentOf(bytes);
    const spans = content.match(/\/Span\s*<<\s*\/ActualText\s*<FEFF[0-9A-F]+>\s*>>\s*BDC[^]*?EMC/g);
    expect(spans).toHaveLength(4);
    for (const span of spans) expect(span.match(/\bTJ\b/g)).toHaveLength(1);
    const words = spans.map((span) => {
      const hex = span.match(/<FEFF([0-9A-F]+)>/)[1];
      return String.fromCharCode(...hex.match(/.{4}/g).map((h) => parseInt(h, 16)));
    });
    expect(words).toEqual(["हिन्दी", "में", "फ़ॉर्म", "भरें"]);
  });

  it("gives marks a width, which copying in Chrome and Preview needs", async () => {
    // In "कुमार" the ु has no advance of its own.
    const { bytes } = await writePdf(["नाम: रवि कुमार"]);
    const doc = await PDFDocument.load(bytes);
    const [fontRef] = doc.getPage(0).node.Resources().lookup(PDFName.of("Font")).values();
    const [cidFont] = doc.context.lookup(fontRef).lookup(PDFName.of("DescendantFonts")).asArray();
    const widths = doc.context.lookup(cidFont).lookup(PDFName.of("W")).asArray();
    // [code [width] code [width] ...]
    const values = widths.filter((_, i) => i % 2 === 1).map((entry) => entry.get(0).asNumber());
    expect(values.length).toBeGreaterThan(5);
    for (const width of values) expect(width).toBeGreaterThan(0);
  });

  it("embeds only the glyphs the text uses, with their ids unchanged", async () => {
    const { bytes, fontFile, glyphIds } = await writePdf(["क्षत्रिय", "श्री", "कि"]);
    expect(fontFile.length).toBeLessThan(fontBytes.length / 10);

    const original = glyphLengths(fontBytes);
    const subset = glyphLengths(fontFile);
    expect(subset).toHaveLength(original.length);
    for (const gid of glyphIds) {
      // The same outline, padded to four bytes. A space has none.
      expect(subset[gid], `glyph ${gid}`).toBe((original[gid] + 3) & ~3);
    }
    const kept = subset.filter((length) => length > 0).length;
    // Glyph 0 is always kept, and a glyph can be built from others.
    expect(kept).toBeGreaterThan(5);
    expect(kept).toBeLessThan(glyphIds.size + 10);

    const doc = await PDFDocument.load(bytes);
    const fonts = doc.getPage(0).node.Resources().lookup(PDFName.of("Font"));
    const [fontRef] = fonts.values();
    const type0 = doc.context.lookup(fontRef);
    expect(type0.get(PDFName.of("Encoding"))).toEqual(PDFName.of("Identity-H"));
    expect(type0.get(PDFName.of("BaseFont")).asString()).toBe("/ABCDEF+NotoSansDevanagari-Regular");
  });
});
