// @vitest-environment node
// Fills in a made-up form the way the viewer does: PDF.js reads the fields
// and gives their ids, the values are stored under those ids, and
// fillCopy() writes the copy. The copy is then read back with pdf-lib and
// PDF.js.

import { PDFDocument, PDFName, PDFRef, PDFString } from "pdf-lib";
import { describe, expect, it } from "vitest";
import { fillCopy, pdfjsId, refFromPdfjsId } from "../src/forms/save.js";
import { readWidgets, textOfEveryObject } from "./readBack.js";

const SCRIPT = "app.alert('ZZSCRIPT')";

function script(context, code = SCRIPT) {
  return context.obj({ S: "JavaScript", JS: PDFString.of(code) });
}

// A form with every kind of field, scripts in all the places a PDF can hold
// them, and the name field moved to an object with generation 2.
async function makeForm() {
  const doc = await PDFDocument.create();
  const { context, catalog } = doc;
  const page = doc.addPage([400, 400]);
  const form = doc.getForm();

  const nameField = form.createTextField("name");
  nameField.addToPage(page, { x: 20, y: 350, width: 200, height: 24 });
  const notes = form.createTextField("notes");
  notes.setText("Kept as it was");
  notes.addToPage(page, { x: 20, y: 310, width: 200, height: 24 });

  const agree = form.createCheckBox("agree");
  agree.addToPage(page, { x: 20, y: 270, width: 16, height: 16 });
  const late = form.createCheckBox("late");
  late.addToPage(page, { x: 60, y: 270, width: 16, height: 16 });
  late.check();

  const year = form.createRadioGroup("year");
  for (const [i, option] of ["first", "second", "third"].entries()) {
    year.addOptionToPage(option, page, { x: 20 + i * 40, y: 230, width: 16, height: 16 });
  }
  year.select("second");
  const meal = form.createRadioGroup("meal");
  for (const [i, option] of ["veg", "nonveg"].entries()) {
    meal.addOptionToPage(option, page, { x: 20 + i * 40, y: 190, width: 16, height: 16 });
  }
  meal.select("veg");

  const hostel = form.createDropdown("hostel");
  hostel.addOptions(["Azad", "Cautley", "Ganga"]);
  hostel.addToPage(page, { x: 20, y: 150, width: 120, height: 24 });
  const subjects = form.createOptionList("subjects");
  subjects.addOptions(["Maths", "Physics", "Chemistry"]);
  subjects.enableMultiselect();
  subjects.addToPage(page, { x: 20, y: 60, width: 120, height: 70 });

  // Scripts: on a field, on a widget (alone and after a non-script action),
  // the calculation order, the document's open action, named scripts, and
  // the page's and the document's additional actions.
  nameField.acroField.dict.set(PDFName.of("AA"), context.obj({ K: script(context) }));
  agree.acroField.getWidgets()[0].dict.set(PDFName.of("A"), context.register(script(context)));
  const reset = context.obj({ S: "ResetForm", Next: [context.register(script(context))] });
  late.acroField.getWidgets()[0].dict.set(PDFName.of("A"), reset);
  doc.getForm().acroForm.dict.set(PDFName.of("CO"), context.obj([nameField.ref]));
  catalog.set(PDFName.of("OpenAction"), context.register(script(context)));
  catalog.set(
    PDFName.of("Names"),
    context.obj({
      JavaScript: context.obj({
        Names: [PDFString.of("start"), context.register(script(context))],
      }),
    }),
  );
  page.node.set(PDFName.of("AA"), context.obj({ O: script(context) }));
  catalog.set(PDFName.of("AA"), context.obj({ WC: script(context) }));

  // Move the name field's widget, which PDF.js names the field by, to a new
  // object with generation 2.
  const [widget] = nameField.acroField.getWidgets();
  const oldRef = context.getObjectRef(widget.dict);
  const newRef = PDFRef.of(context.largestObjectNumber + 1, 2);
  context.assign(newRef, widget.dict);
  context.delete(oldRef);
  for (const array of [nameField.acroField.Kids(), page.node.Annots()]) {
    array.asArray().forEach((item, i) => item === oldRef && array.set(i, newRef));
  }

  return doc.save({ useObjectStreams: false });
}

// What the viewer would have stored after someone filled in the form.
function filledValues(widgets) {
  const of = (field, pick = () => true) =>
    widgets.filter((w) => w.fieldName === field && pick(w)).map((w) => w.id);
  const values = new Map();
  const [name] = of("name");
  values.set(name, { value: "Ravi Kumar" });
  values.set(of("agree")[0], { value: true });
  values.set(of("late")[0], { value: false });
  // Picked "third"; PDF.js sets the rest of the group to false.
  for (const id of of("year")) values.set(id, { value: false });
  values.set(of("year", (w) => w.buttonValue === "third")[0], { value: true });
  // "veg" was chosen in the file and never touched: PDF.js stores false for
  // the others only.
  values.set(of("meal", (w) => w.buttonValue === "nonveg")[0], { value: false });
  values.set(of("hostel")[0], { value: "Ganga" });
  values.set(of("subjects")[0], { value: ["Maths", "Chemistry"] });
  values.set("pdfjs_internal_editor_0", { value: "not a field" });
  return values;
}

describe("PDF.js ids", () => {
  it("names objects with and without a generation", () => {
    expect(pdfjsId(PDFRef.of(23, 0))).toBe("23R");
    expect(pdfjsId(PDFRef.of(23, 2))).toBe("23R2");
    expect(refFromPdfjsId("23R")).toBe(PDFRef.of(23, 0));
    expect(refFromPdfjsId("23R2")).toBe(PDFRef.of(23, 2));
    expect(refFromPdfjsId("pdfjs_internal_editor_0")).toBeNull();
  });
});

describe("fillCopy", () => {
  it("writes the values by object reference, including generation 2", async () => {
    const original = await makeForm();
    const widgets = await readWidgets(original);
    expect(widgets.find((w) => w.fieldName === "name").id).toMatch(/^\d+R2$/);

    const copy = await fillCopy(original, filledValues(widgets));
    const form = (await PDFDocument.load(copy)).getForm();

    expect(form.getTextField("name").getText()).toBe("Ravi Kumar");
    expect(form.getTextField("notes").getText()).toBe("Kept as it was");
    expect(form.getCheckBox("agree").isChecked()).toBe(true);
    expect(form.getCheckBox("late").isChecked()).toBe(false);
    expect(form.getRadioGroup("year").getSelected()).toBe("third");
    expect(form.getRadioGroup("meal").getSelected()).toBe("veg");
    expect(form.getDropdown("hostel").getSelected()).toEqual(["Ganga"]);
    expect(form.getOptionList("subjects").getSelected()).toEqual(["Maths", "Chemistry"]);
  });

  it("sets /AS on every radio button and check box", async () => {
    const original = await makeForm();
    const copy = await fillCopy(original, filledValues(await readWidgets(original)));
    const form = (await PDFDocument.load(copy)).getForm();

    const states = (field) =>
      form
        .getField(field)
        .acroField.getWidgets()
        .map((w) => w.getAppearanceState()?.decodeText());
    // pdf-lib names radio buttons' on-states by position, with the option
    // names in /Opt.
    expect(states("year")).toEqual(["Off", "Off", "2"]);
    expect(states("meal")).toEqual(["0", "Off"]);
    expect(states("agree")).toEqual(["Yes"]);
    expect(states("late")).toEqual(["Off"]);
  });

  it("reads back the same in PDF.js", async () => {
    const original = await makeForm();
    const copy = await fillCopy(original, filledValues(await readWidgets(original)));
    const widgets = await readWidgets(copy);
    const value = (field) => widgets.find((w) => w.fieldName === field).fieldValue;

    expect(value("name")).toBe("Ravi Kumar");
    expect(value("agree")).toBe("Yes");
    expect(value("late")).toBe("Off");
    expect(value("year")).toBe("third");
    expect(value("hostel")).toEqual(["Ganga"]);
    expect(value("subjects")).toEqual(["Maths", "Chemistry"]);
  });

  it("removes every script and keeps the fields fillable", async () => {
    const original = await makeForm();
    const copy = await fillCopy(original, filledValues(await readWidgets(original)));
    const doc = await PDFDocument.load(copy);

    const text = textOfEveryObject(doc);
    expect(text).not.toContain("ZZSCRIPT");
    expect(text).not.toContain("/JavaScript");
    expect(text).not.toContain("/AA");
    // The reset action stays; only the script chained after it goes.
    expect(text).toContain("/ResetForm");

    const acroForm = doc.catalog.lookup(PDFName.of("AcroForm"));
    expect(acroForm.has(PDFName.of("CO"))).toBe(false);
    expect(acroForm.get(PDFName.of("NeedAppearances")).toString()).toBe("false");
    expect(doc.catalog.has(PDFName.of("OpenAction"))).toBe(false);

    const form = doc.getForm();
    expect(form.getFields()).toHaveLength(8);
    expect(form.getFields().every((field) => !field.isReadOnly())).toBe(true);
  });

  it("fills in a read-only field only if the form works it out with a script", async () => {
    const doc = await PDFDocument.create();
    const page = doc.addPage([400, 300]);
    const form = doc.getForm();
    const box = (y) => ({ x: 20, y, width: 120, height: 20 });
    const workedOut = (field) => {
      field.acroField.dict.set(PDFName.of("AA"), doc.context.obj({ C: script(doc.context) }));
      field.enableReadOnly();
    };
    // A total, as forms make one.
    const total = form.createTextField("total");
    total.addToPage(page, box(250));
    workedOut(total);
    // One shown twice, with the script on the field above its two widgets.
    const subtotal = form.createTextField("subtotal");
    subtotal.addToPage(page, box(210));
    subtotal.addToPage(page, box(170));
    workedOut(subtotal);
    // Read-only for another reason: the office filled it in.
    const office = form.createTextField("office");
    office.setText("SO/KIT/1");
    office.addToPage(page, box(130));
    office.enableReadOnly();
    const original = await doc.save();

    const widgets = await readWidgets(original);
    const id = (field, nth = 0) => widgets.filter((w) => w.fieldName === field)[nth].id;
    const values = new Map([
      [id("total"), { value: "50" }],
      [id("subtotal", 1), { value: "40" }],
      [id("office"), { value: "Changed" }],
    ]);
    const saved = (await PDFDocument.load(await fillCopy(original, values))).getForm();
    const field = (name) => saved.getTextField(name);

    expect(["total", "subtotal", "office"].map((name) => field(name).getText())).toEqual([
      "50",
      "40",
      "SO/KIT/1",
    ]);
    // With the scripts gone, nothing else would fill those two in, so what
    // was typed can be changed in the copy.
    expect(["total", "subtotal", "office"].map((name) => field(name).isReadOnly())).toEqual([
      false,
      false,
      true,
    ]);
  });

  it("isn't saved without typed Hindi when the Hindi font can't be had", async () => {
    const original = await makeForm();
    const widgets = await readWidgets(original);
    const values = new Map([[widgets.find((w) => w.fieldName === "name").id, { value: "रवि" }]]);
    const getShaper = async () => {
      throw new Error("offline");
    };

    await expect(fillCopy(original, values)).rejects.toThrow("The Hindi font is not configured");
    await expect(fillCopy(original, values, [], { getShaper })).rejects.toThrow("offline");
  });

  it("explains that protected PDFs can't be saved", async () => {
    const doc = await PDFDocument.create();
    doc.addPage();
    doc.context.trailerInfo.Encrypt = doc.context.obj({ Filter: "Standard" });
    const bytes = await doc.save();

    await expect(fillCopy(bytes, new Map())).rejects.toThrow("This PDF is protected");
  });
});
