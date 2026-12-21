// Fills in a made-up form through PDF.js's real field layer, using only the
// keyboard, then saves the copy and reads it back.
import { within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PDFDocument, PDFName, PDFString } from "pdf-lib";
import { afterEach, describe, expect, it } from "vitest";

import { WORKED_OUT_HINT } from "../src/forms/fields.js";
import { openForm } from "../src/forms/index.jsx";
import { fillCopy } from "../src/forms/save.js";

async function makeForm() {
  const doc = await PDFDocument.create();
  const page = doc.addPage([400, 300]);
  const form = doc.getForm();
  form.createTextField("name").addToPage(page, { x: 20, y: 250, width: 200, height: 24 });
  form.createCheckBox("agree").addToPage(page, { x: 20, y: 210, width: 16, height: 16 });
  const year = form.createRadioGroup("year");
  year.addOptionToPage("first", page, { x: 20, y: 170, width: 16, height: 16 });
  year.addOptionToPage("second", page, { x: 60, y: 170, width: 16, height: 16 });
  const hostel = form.createDropdown("hostel");
  hostel.addOptions(["Azad", "Ganga"]);
  hostel.addToPage(page, { x: 20, y: 120, width: 120, height: 24 });
  return doc.save();
}

let task;

afterEach(async () => {
  document.body.replaceChildren();
  await task?.destroy();
});

describe("PDF.js form fields", () => {
  it("can be filled in by keyboard, and the copy keeps the values", async () => {
    const user = userEvent.setup();
    // The legacy build runs PDF.js's parser in the test itself.
    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    task = pdfjs.getDocument({ data: await makeForm(), isEvalSupported: false, verbosity: 0 });
    const pdf = await task.promise;
    const form = await openForm(pdf, pdfjs);
    const div = document.createElement("div");
    document.body.append(div);
    const fields = await form.showFields({
      page: await pdf.getPage(1),
      div,
      scale: 1,
      canvasMap: new Map(),
    });

    await user.tab();
    expect(document.activeElement).toHaveAttribute("name", "name");
    await user.keyboard("Ravi");
    await user.tab();
    await user.keyboard(" ");
    // A radio group is one Tab stop; the arrow keys choose within it.
    await user.tab();
    expect(document.activeElement).toHaveAttribute("name", "year");
    await user.keyboard("{ArrowRight}");
    await user.tab();
    expect(document.activeElement.tagName).toBe("SELECT");
    await user.selectOptions(document.activeElement, "Ganga");

    expect(div.querySelector("input[type=text]")).toHaveValue("Ravi");
    expect(div.querySelector("input[type=checkbox]")).toBeChecked();
    expect(div.querySelectorAll("input[type=radio]")[1]).toBeChecked();

    // The values live in the document, not in the inputs.
    fields.zoom(2);
    fields.destroy();
    expect(div.querySelector("input")).toBeNull();

    // jsdom's typed arrays aren't the ones pdf-lib checks for; a browser's are.
    const bytes = new Uint8Array(await pdf.getData());
    const copy = await fillCopy(bytes, pdf.annotationStorage.serializable.map);
    const saved = (await PDFDocument.load(copy)).getForm();
    expect(saved.getTextField("name").getText()).toBe("Ravi");
    expect(saved.getCheckBox("agree").isChecked()).toBe(true);
    expect(saved.getRadioGroup("year").getSelected()).toBe("second");
    expect(saved.getDropdown("hostel").getSelected()).toEqual(["Ganga"]);
  });

  it("can be typed in when the form works them out, even read-only, and say why", async () => {
    const doc = await PDFDocument.create();
    const page = doc.addPage([400, 300]);
    const form = doc.getForm();
    const calculate = doc.context.obj({
      C: { S: "JavaScript", JS: PDFString.of("event.value = 1;") },
    });
    const field = (name, y, { worked, readOnly, text } = {}) => {
      const made = form.createTextField(name);
      if (text) made.setText(text);
      made.addToPage(page, { x: 20, y, width: 120, height: 20 });
      if (worked) made.acroField.dict.set(PDFName.of("AA"), calculate);
      if (readOnly) made.enableReadOnly();
    };
    field("total", 250, { worked: true, readOnly: true });
    field("amount", 210, { worked: true });
    field("office", 170, { readOnly: true, text: "SO/KIT/1" });

    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    task = pdfjs.getDocument({ data: await doc.save(), isEvalSupported: false, verbosity: 0 });
    const pdf = await task.promise;
    const div = document.createElement("div");
    document.body.append(div);
    // The page canvas draws read-only fields on canvases of their own, which
    // the layer puts in the fields: one before they're shown, more each time
    // the page is drawn again.
    const ids = new Map(
      (await (await pdf.getPage(1)).getAnnotations()).map((a) => [a.fieldName, a.id]),
    );
    const canvasMap = new Map();
    const drawn = () => {
      for (const name of ["total", "office"])
        canvasMap.set(ids.get(name), document.createElement("canvas"));
    };
    drawn();
    const shown = await (
      await openForm(pdf, pdfjs)
    ).showFields({
      page: await pdf.getPage(1),
      div,
      scale: 1,
      canvasMap,
    });
    drawn();
    shown.refresh();
    const box = (name) => within(div).getByRole("textbox", { name });
    const section = (name) => div.querySelector(`section[data-annotation-id="${ids.get(name)}"]`);

    // Nothing is laid over what's typed. The other read-only field is still
    // shown as the PDF draws it.
    expect(section("total").querySelector("canvas")).toBeNull();
    expect(section("office").querySelector("canvas")).not.toBeNull();
    expect(box("total")).toBeEnabled();
    expect(box("total")).toHaveAccessibleDescription(WORKED_OUT_HINT);
    expect(box("amount")).toHaveAccessibleDescription(WORKED_OUT_HINT);
    await userEvent.setup().type(box("total"), "50");
    expect(pdf.annotationStorage.getRawValue(box("total").dataset.elementId)).toEqual({
      value: "50",
    });

    // Read-only for another reason: left as it is.
    expect(box("office")).toBeDisabled();
    expect(box("office")).not.toHaveAccessibleDescription();
  });
});
