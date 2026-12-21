// @vitest-environment node
// Hindi, and other text the standard PDF font can't write, in a filled-in
// copy: in form fields, as the field's value and its appearance, and in added
// text. Mixed text switches fonts per run. Read back with pdf-lib and PDF.js.

import {
  decodePDFRawStream,
  PDFDocument,
  PDFHexString,
  PDFName,
  PDFStream,
  StandardFonts,
} from "pdf-lib";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { needsShaping, splitRuns, standardFontCanWrite } from "../src/forms/charset.js";
import { fillCopy } from "../src/forms/save.js";
import { loadTestShaper, pdfOpener, shownLines } from "./readBack.js";

const { writerCode } = vi.hoisted(() => ({ writerCode: { loads: 0 } }));

// Counts loads of the code that writes Hindi into the copy.
vi.mock("../src/forms/mixedText.js", async (importOriginal) => {
  writerCode.loads += 1;
  return importOriginal();
});

const open = pdfOpener();
let shaper;
let original;

beforeAll(async () => {
  shaper = await loadTestShaper();
  original = await makeForm();
});

// A made-up form: text fields, one of several lines, a dropdown with a Hindi
// option, and a field the file already filled in with Hindi but gave no
// appearance.
async function makeForm() {
  const doc = await PDFDocument.create();
  const page = doc.addPage([500, 500]);
  const form = doc.getForm();
  const box = (y, height = 24) => ({ x: 20, y, width: 300, height });
  form.createTextField("name").addToPage(page, box(440));
  form.createTextField("mixed").addToPage(page, box(400));
  form.createTextField("latin").addToPage(page, box(360));
  const address = form.createTextField("address");
  address.enableMultiline();
  address.addToPage(page, box(260, 60));
  // Sized to fit, as many forms ask.
  address.setFontSize(0);
  const hostel = form.createDropdown("hostel");
  hostel.addOptions(["Azad", "गंगा"]);
  hostel.addToPage(page, box(220));
  const kept = form.createTextField("kept");
  kept.addToPage(page, box(180));
  kept.acroField.setValue(PDFHexString.fromText("पहले से"));
  kept.acroField.getWidgets()[0].dict.delete(PDFName.of("AP"));
  return doc.save({ updateFieldAppearances: false });
}

// What the viewer stores for each field, by PDF.js's widget ids.
async function valuesFor(fields) {
  const annotations = await (await (await open(original)).getPage(1)).getAnnotations();
  const id = (name) => annotations.find((a) => a.fieldName === name).id;
  return new Map(Object.entries(fields).map(([name, value]) => [id(name), { value }]));
}

const getShaper = async () => shaper;

// The drawing instructions of a field's appearance, as text.
async function appearanceOf(bytes, fieldName) {
  const doc = await PDFDocument.load(bytes);
  const [widget] = doc.getForm().getField(fieldName).acroField.getWidgets();
  const stream = doc.context.lookup(widget.getNormalAppearance());
  expect(stream).toBeInstanceOf(PDFStream);
  return {
    content: new TextDecoder("latin1").decode(decodePDFRawStream(stream).decode()),
    fonts: stream.dict.lookup(PDFName.of("Resources")).lookup(PDFName.of("Font")),
  };
}

describe("text the standard font can't write", () => {
  it("is everything outside WinAnsi, as pdf-lib's Helvetica has it", async () => {
    const doc = await PDFDocument.create();
    const helvetica = new Set((await doc.embedFont(StandardFonts.Helvetica)).getCharacterSet());
    const differ = [];
    for (let codePoint = 0; codePoint < 0x3000; codePoint++) {
      if (standardFontCanWrite(codePoint) !== helvetica.has(codePoint)) differ.push(codePoint);
    }
    expect(differ).toEqual([]);

    expect(needsShaping("Ravi Kumar, café – “ok”")).toBe(false);
    expect(needsShaping("two\nlines")).toBe(false);
    expect(needsShaping("₹500")).toBe(true);
    expect(needsShaping("रवि")).toBe(true);
  });

  it("is split into runs for each font, with spaces going with the text before them", () => {
    const runs = (text) => splitRuns(text).map(({ text: run, shaped }) => [run, shaped]);
    expect(runs("Ravi रवि")).toEqual([
      ["Ravi ", false],
      ["रवि", true],
    ]);
    expect(runs("रवि Kumar ₹500")).toEqual([
      ["रवि ", true],
      ["Kumar ", false],
      ["₹", true],
      ["500", false],
    ]);
    expect(runs(" रवि")).toEqual([[" रवि", true]]);
  });
});

describe("a filled-in copy", () => {
  // First, before anything else in this file loads the Hindi code.
  it("doesn't load anything for Hindi when there's none", async () => {
    const shaperWanted = vi.fn(getShaper);
    const values = await valuesFor({ latin: "Ravi Kumar" });
    const items = [{ page: 1, type: "text", text: "Hostel: Ganga", x: 20, y: 100, size: 12 }];

    await fillCopy(original, values, items, { getShaper: shaperWanted });

    expect(shaperWanted).not.toHaveBeenCalled();
    expect(writerCode.loads).toBe(0);
  });

  it("keeps typed Hindi as the field's value, and shows it in its appearance", async () => {
    const values = await valuesFor({
      name: "रवि कुमार",
      mixed: "Ravi रवि",
      address: "पता: 12 गंगा भवन\nरुड़की",
      hostel: "गंगा",
    });
    const items = [
      { page: 1, type: "text", text: "श्री ₹500", x: 20, y: 100, size: 12 },
      { page: 1, type: "text", text: "Ravi रवि", x: 20, y: 60, size: 12 },
    ];

    const copy = await fillCopy(original, values, items, { getShaper });

    // The values, exactly as typed, in pdf-lib and in PDF.js.
    const form = (await PDFDocument.load(copy)).getForm();
    expect(form.getTextField("name").getText()).toBe("रवि कुमार");
    expect(form.getTextField("mixed").getText()).toBe("Ravi रवि");
    expect(form.getTextField("address").getText()).toBe("पता: 12 गंगा भवन\nरुड़की");
    expect(form.getDropdown("hostel").getSelected()).toEqual(["गंगा"]);
    const annotations = await (await (await open(copy)).getPage(1)).getAnnotations();
    expect(annotations.find((a) => a.fieldName === "name").fieldValue).toBe("रवि कुमार");

    // What's drawn reads back as typed: the added text, then the fields.
    const lines = await shownLines(open, copy);
    expect(lines.map((line) => line.text)).toEqual([
      "श्री ₹500",
      "Ravi रवि",
      "रवि कुमार",
      "Ravi रवि",
      "पता: 12 गंगा भवन",
      "रुड़की",
      "गंगा",
      // A field nobody changed is drawn too, once the Hindi font is there.
      "पहले से",
    ]);
    // Both lines of the address fit in its box, which is 60 points tall from 260.
    for (const { y } of lines.slice(4, 6)) {
      expect(y).toBeGreaterThan(260);
      expect(y).toBeLessThan(320);
    }
  });

  it("writes mixed text in Helvetica and the shaped font, a run each", async () => {
    const copy = await fillCopy(original, await valuesFor({ mixed: "Ravi रवि" }), [], {
      getShaper,
    });
    const { content, fonts } = await appearanceOf(copy, "mixed");

    expect(fonts.keys().map(String).sort()).toEqual(["/Helvetica", "/Shaped"]);
    // "Ravi " in Helvetica, then "रवि" in the shaped font, in that order.
    const helvetica = content.search(/\/Helvetica [\d.]+ Tf[^]*?<5261766920> Tj/);
    const shaped = content.search(/\/Shaped [\d.]+ Tf[^]*?TJ/);
    expect(helvetica).toBeGreaterThan(-1);
    expect(shaped).toBeGreaterThan(helvetica);

    // All Hindi is written in the shaped font alone.
    const hindi = await appearanceOf(
      await fillCopy(original, await valuesFor({ name: "रवि कुमार" }), [], { getShaper }),
      "name",
    );
    expect(hindi.content).toMatch(/\/Shaped [\d.]+ Tf/);
    expect(hindi.content).not.toMatch(/\bTj\b/);
  });

  it("ends text with a space only after its last run", async () => {
    // Acrobat copies the glyphs between runs too, so a space after "₹" would
    // copy as "₹ 500". One after the end keeps the next text apart.
    const items = [
      { page: 1, type: "text", text: "श्री ₹500", x: 20, y: 100, size: 12 },
      { page: 1, type: "text", text: "Ravi रवि", x: 20, y: 60, size: 12 },
    ];
    const copy = await fillCopy(original, new Map(), items, { getShaper });
    const doc = await PDFDocument.load(copy);
    const content = doc
      .getPage(0)
      .node.Contents()
      .asArray()
      .map((ref) =>
        new TextDecoder("latin1").decode(decodePDFRawStream(doc.context.lookup(ref)).decode()),
      )
      .join("\n");
    // What each shaped block draws after its last word.
    const afterWords = content
      .match(/\/Shaped-\d+ [\d.]+ Tf[^]*?\bET\b/g)
      .map((block) => block.slice(block.lastIndexOf("EMC")));
    expect(afterWords).toHaveLength(2);
    expect(afterWords[0]).not.toMatch(/<[0-9A-F]+>/);
    expect(afterWords[1]).toMatch(/<[0-9A-F]{4}>/);
  });

  it("leaves a field nobody changed as it was when the Hindi font can't be had", async () => {
    const copy = await fillCopy(original, await valuesFor({ latin: "Ravi" }), []);
    const form = (await PDFDocument.load(copy)).getForm();
    expect(form.getTextField("kept").getText()).toBe("पहले से");
  });

  it("names characters neither font has, and where they are", async () => {
    const values = await valuesFor({ name: "रवि 😀" });
    const items = [{ page: 1, type: "text", text: "தமிழ்", x: 20, y: 100, size: 12 }];

    await expect(fillCopy(original, values, items, { getShaper })).rejects.toThrow(
      "Some characters can't be written in a copy: 😀 (name), த ம ி ழ ் (text added on page 1).",
    );
  });
});
