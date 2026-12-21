// Fills in the two made-up forms in samples/ the way someone would in the
// viewer, saves a copy of each and reads it back from the saved file.
//
// - sports-kit-loan-form.pdf has fields, a name field on both pages, radio
//   buttons whose export values aren't their words, and scripts (a read-only
//   total worked out by a script, and an /OpenAction). It's filled in through
//   PDF.js's real field layer, finding each field by the name a screen
//   reader says.
// - tour-application-flat.pdf has no fields: text and ticks are added on a
//   portrait, a landscape and a rotated page.
import { within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { decodePDFRawStream, PDFDict, PDFDocument, PDFName } from "pdf-lib";
import { beforeAll, describe, expect, it } from "vitest";

import { newItem } from "../src/forms/added.js";
import { WORKED_OUT_HINT } from "../src/forms/fields.js";
import { openForm } from "../src/forms/index.jsx";
import { fillCopy } from "../src/forms/save.js";
import {
  close,
  lastTickOnScreen,
  loadTestShaper,
  pdfOpener,
  read,
  shownLines,
  textOfEveryObject,
  textOnScreen,
} from "./readBack.js";

const open = pdfOpener();
let shaper;

beforeAll(async () => {
  shaper = await loadTestShaper();
});

const getShaper = async () => shaper;

// The box a drawing reaches, [left, bottom, right, top], from its moves, lines,
// curves and rectangles. The sample's drawings only move their origin with
// cm, inside q … Q. A circle's curve points reach exactly as far as it does.
function drawnBox(content) {
  const saved = [];
  let [x0, y0] = [0, 0];
  let operands = [];
  const xs = [];
  const ys = [];
  for (const token of content.split(/\s+/).filter(Boolean)) {
    if (/^-?[\d.]+$/.test(token)) {
      operands.push(Number(token));
      continue;
    }
    if (token === "q") saved.push([x0, y0]);
    if (token === "Q") [x0, y0] = saved.pop();
    if (token === "cm") [x0, y0] = [x0 + operands[4], y0 + operands[5]];
    if (["m", "l", "c"].includes(token)) {
      for (let i = 0; i < operands.length; i += 2) {
        xs.push(x0 + operands[i]);
        ys.push(y0 + operands[i + 1]);
      }
    }
    if (token === "re") {
      const [x, y, width, height] = operands;
      xs.push(x0 + x, x0 + x + width);
      ys.push(y0 + y, y0 + y + height);
    }
    operands = [];
  }
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

// Every drawing of a check box or radio button: normal, pressed and under the
// mouse, each on and off.
function drawings(widget) {
  const streams = Object.values(widget.getAppearances() ?? {}).flatMap((look) =>
    look instanceof PDFDict ? look.keys().map((state) => look.lookup(state)) : [look],
  );
  return streams.map((stream) =>
    new TextDecoder("latin1").decode(decodePDFRawStream(stream).decode()),
  );
}

describe("the sample form with fields", () => {
  const original = read("../../samples/sports-kit-loan-form.pdf");

  // Both pages' fields, as the viewer shows them.
  async function showForm() {
    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    const pdf = await open(original);
    const form = await openForm(pdf, pdfjs);
    const pages = [];
    for (const number of [1, 2]) {
      const div = document.createElement("div");
      document.body.append(div);
      await form.showFields({
        page: await pdf.getPage(number),
        div,
        scale: 1,
        canvasMap: new Map(),
      });
      pages.push(within(div));
    }
    return { pdf, pages };
  }

  it("is filled in by field name, including Hindi, and the copy holds what was typed", async () => {
    const user = userEvent.setup();
    const { pdf, pages } = await showForm();
    const [first, second] = pages;

    await user.type(first.getByRole("textbox", { name: "Name" }), "रवि कुमार");
    await user.type(first.getByRole("textbox", { name: "Department" }), "Civil Engineering");
    await user.click(first.getByRole("radio", { name: "Programme: Postgraduate" }));
    await user.selectOptions(first.getByRole("combobox", { name: "Kit" }), "Cricket bat");
    await user.type(first.getByRole("textbox", { name: "Days, 1 to 7" }), "5");
    await user.click(
      first.getByRole("checkbox", {
        name: "I will return the kit within 7 days, as I received it",
      }),
    );
    await user.type(
      first.getByRole("textbox", { name: "Address while on leave" }),
      "12 गंगा भवन{Enter}Roorkee",
    );

    // The name typed on page 1 shows on page 2 too. No script ran: the total
    // and the date are still empty.
    expect(second.getByRole("textbox", { name: "Name" })).toHaveValue("रवि कुमार");
    const total = first.getByRole("textbox", {
      name: "Total fee in rupees, worked out from the days",
    });
    expect(total).toHaveValue("");
    expect(first.getByRole("textbox", { name: "Date" })).toHaveValue("");

    // The PDF makes the total read-only, for its script to fill in. Here the
    // reader types it, and is told why.
    expect(total).toHaveAccessibleDescription(WORKED_OUT_HINT);
    await user.type(total, "50");

    const copy = await fillCopy(original, pdf.annotationStorage.serializable.map, [], {
      getShaper,
    });

    const form = (await PDFDocument.load(copy)).getForm();
    expect(form.getTextField("name").getText()).toBe("रवि कुमार");
    expect(form.getTextField("department").getText()).toBe("Civil Engineering");
    // The export value, not the words beside the button.
    expect(form.getRadioGroup("programme").getSelected()).toBe("PG");
    expect(form.getDropdown("kit").getSelected()).toEqual(["Cricket bat"]);
    expect(form.getTextField("days").getText()).toBe("5");
    expect(form.getCheckBox("agree").isChecked()).toBe(true);
    expect(form.getTextField("address").getText()).toBe("12 गंगा भवन\nRoorkee");
    // The typed total, in a field that can be changed now its script is gone.
    expect(form.getTextField("total").getText()).toBe("50");
    expect(form.getTextField("total").isReadOnly()).toBe(false);
    for (const untouched of ["date", "returned"]) {
      expect(form.getTextField(untouched).getText() ?? "").toBe("");
    }

    // The name is drawn on both pages, in the Hindi font.
    const drawn = async (page) => (await shownLines(open, copy, page)).map((line) => line.text);
    expect(await drawn(1)).toEqual(
      expect.arrayContaining(["रवि कुमार", "Civil Engineering", "50", "12 गंगा भवन", "Roorkee"]),
    );
    expect(await drawn(2)).toEqual(expect.arrayContaining(["रवि कुमार"]));
  });

  it("draws its check box and radio buttons filling their boxes, as the page outlines them", async () => {
    const form = (await PDFDocument.load(original)).getForm();
    for (const field of [form.getCheckBox("agree"), form.getRadioGroup("programme")]) {
      for (const widget of field.acroField.getWidgets()) {
        const { width, height } = widget.getRectangle();
        const all = drawings(widget);
        expect(all.length).toBeGreaterThanOrEqual(6);
        // Each starts with its background, which fills the box. reportlab drew
        // the radio buttons' at 70%, in the lower-left corner, so the page's
        // full-size circle showed around them: two circles.
        for (const drawing of all) {
          const [left, bottom, right, top] = drawnBox(drawing);
          expect(left).toBeCloseTo(0);
          expect(bottom).toBeCloseTo(0);
          expect(right).toBeCloseTo(width);
          expect(top).toBeCloseTo(height);
        }
      }
    }
  });

  it("shows its check box and radio buttons without a square around them", async () => {
    const {
      pages: [first],
    } = await showForm();
    const border = (field) => field.closest("section").style.borderWidth;

    // Their own drawing has their border. PDF.js would add a square of its own.
    expect(border(first.getByRole("radio", { name: "Programme: Postgraduate" }))).toMatch(/^0/);
    expect(
      border(
        first.getByRole("checkbox", {
          name: "I will return the kit within 7 days, as I received it",
        }),
      ),
    ).toMatch(/^0/);
    // Other fields keep theirs.
    expect(border(first.getByRole("textbox", { name: "Department" }))).toBe("1px");
  });

  it("loses its scripts in the copy", async () => {
    const copy = await fillCopy(original, new Map());
    const before = await PDFDocument.load(original);
    const after = await PDFDocument.load(copy);

    // The sample has them: a calculated total and a script run on opening.
    expect(textOfEveryObject(before)).toContain("/JavaScript");
    expect(before.catalog.has(PDFName.of("OpenAction"))).toBe(true);
    expect(before.getForm().acroForm.dict.has(PDFName.of("CO"))).toBe(true);

    const text = textOfEveryObject(after);
    expect(text).not.toContain("/JavaScript");
    expect(text).not.toContain("getField");
    expect(text).not.toContain("/AA");
    expect(after.catalog.has(PDFName.of("OpenAction"))).toBe(false);
    expect(after.getForm().acroForm.dict.has(PDFName.of("CO"))).toBe(false);
    // The fields are all still there to fill in.
    expect(
      after
        .getForm()
        .getFields()
        .map((field) => field.getName()),
    ).toEqual(
      before
        .getForm()
        .getFields()
        .map((field) => field.getName()),
    );
  });
});

describe("the sample form without fields", () => {
  const original = read("../../samples/tour-application-flat.pdf");
  const SCALE = 1.25;

  // What goes on each page: text written on the line after a label, and a
  // tick in the box before an option.
  const FILL = [
    { page: 1, after: "Name of the student", text: "रवि कुमार", tick: "Train" },
    { page: 2, column: "From", row: "1", text: "Roorkee" },
    { page: 3, after: "Name of the student", text: "Ravi रवि", tick: "Yes" },
  ];

  it("keeps added text and ticks where they were put, on every page, the right way up", async () => {
    const pdf = await open(original);
    const items = [];
    const placed = [];
    for (const fill of FILL) {
      const page = await pdf.getPage(fill.page);
      const viewport = page.getViewport({ scale: SCALE });
      const text = await textOnScreen(page, viewport);
      const find = (str) => text.find((item) => item.str === str);

      // On the label's baseline, just after it; or in a table's column, on
      // the row's baseline.
      const at = fill.after
        ? { left: find(fill.after).left + find(fill.after).width + 8, top: find(fill.after).top }
        : { left: find(fill.column).left, top: find(fill.row).top };
      items.push({
        ...newItem(viewport, SCALE, fill.page, "text", at.left, at.top),
        text: fill.text,
      });
      placed.push({ fill, at });

      if (fill.tick) {
        // The box is 4 mm wide, 2 mm before the option's words.
        const option = find(fill.tick);
        const tickAt = { left: option.left - 4 * 2.835 * SCALE, top: option.top - 3 * SCALE };
        items.push(newItem(viewport, SCALE, fill.page, "tick", tickAt.left, tickAt.top));
        placed[placed.length - 1].tickAt = tickAt;
      }
    }

    const copy = await fillCopy(original, new Map(), items, { getShaper });
    const saved = await open(copy);

    for (const { fill, at, tickAt } of placed) {
      const page = await saved.getPage(fill.page);
      const viewport = page.getViewport({ scale: SCALE });
      // The text on the line where it was put, reading as typed.
      const line = (await textOnScreen(page, viewport)).filter(
        (item) => item.str && close(item.top, at.top, SCALE) && item.left >= at.left - SCALE,
      );
      expect(
        line
          .map((item) => item.str)
          .join("")
          .trim(),
        `page ${fill.page}`,
      ).toBe(fill.text);
      // It starts where it was put, within 1 point, upright and left to right.
      const words = line.filter((item) => item.str.trim());
      expect(close(words[0].left, at.left, SCALE), `page ${fill.page}`).toBe(true);
      const size = 12 * SCALE;
      for (const { matrix } of words) {
        expect(matrix.map((n) => Math.round(n * 100) / 100 || 0)).toEqual([size, 0, 0, -size]);
      }

      if (tickAt) {
        // The tick's 16 x 16 box is 14 points wide, centred where it was put.
        const { left, top, right, bottom } = await lastTickOnScreen(page, viewport);
        const half = 7 * SCALE;
        const expected = [
          tickAt.left - half,
          tickAt.top - half,
          tickAt.left + half,
          tickAt.top + half,
        ];
        [left, top, right, bottom].forEach((actual, i) =>
          expect(close(actual, expected[i], SCALE), `tick on page ${fill.page}`).toBe(true),
        );
      }
    }

    // The pages keep their shapes: landscape, and stored sideways but turned.
    const pages = (await PDFDocument.load(copy)).getPages();
    expect(pages.map((page) => page.getRotation().angle)).toEqual([0, 0, 90]);
    const [, landscape] = pages;
    expect(landscape.getWidth()).toBeGreaterThan(landscape.getHeight());
  });
});
