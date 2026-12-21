// Makes the filled-in copy that Download saves. This file and pdf-lib are
// only downloaded the first time someone saves a copy.
//
// Text the standard font can't write, like Hindi or ₹, is written with the
// shaped font (mixedText.js), which is loaded only when it's needed.
//
// The values come from PDF.js's annotation storage, which knows each field
// by the object number of its widget: "23R", or "23R2" when the object's
// generation isn't 0. The same widget is found in pdf-lib by that object
// reference, never by the field's name, because names can repeat or be
// missing.

import {
  degrees,
  LineCapStyle,
  PDFArray,
  PDFBool,
  PDFCheckBox,
  PDFDict,
  PDFDocument,
  PDFDropdown,
  PDFHexString,
  PDFName,
  PDFOptionList,
  PDFRadioGroup,
  PDFRef,
  PDFStream,
  PDFTextField,
  rgb,
  StandardFonts,
} from "pdf-lib";

import { pageRotation, TICK_PATH, TICK_STROKE } from "./added.js";
import { needsShaping } from "./charset.js";
import { FormSaveError, MISSING_HINDI_MESSAGE } from "./errors.js";

export { FormSaveError };

const name = (text) => PDFName.of(text);
const OFF = name("Off");

// The id PDF.js gives the object behind a PDFRef.
export function pdfjsId(ref) {
  const { objectNumber, generationNumber } = ref;
  return generationNumber === 0 ? `${objectNumber}R` : `${objectNumber}R${generationNumber}`;
}

// The PDFRef behind a PDF.js id, or null for ids that aren't objects (such as
// the ids of annotations drawn in the viewer).
export function refFromPdfjsId(id) {
  const match = /^(\d+)R(\d*)$/.exec(id);
  if (!match) return null;
  return PDFRef.of(Number(match[1]), match[2] ? Number(match[2]) : 0);
}

// Every widget of every field, by the reference of the widget's object.
function widgetsByRef(doc, form) {
  const refOf = new Map();
  for (const [ref, object] of doc.context.enumerateIndirectObjects()) refOf.set(object, ref);
  const widgets = new Map();
  for (const field of form.getFields()) {
    for (const widget of field.acroField.getWidgets()) {
      const ref = refOf.get(widget.dict);
      if (ref) widgets.set(ref, { field, widget });
    }
  }
  return widgets;
}

// The stored values, grouped by field: field -> Map(widget dict -> stored
// value). pdf-lib makes new widget objects on each getWidgets() call, so
// widgets are told apart by their dictionaries.
function valuesByField(widgets, values) {
  const fields = new Map();
  for (const [id, stored] of values) {
    const ref = refFromPdfjsId(id);
    const found = ref && widgets.get(ref);
    if (!found || !stored || typeof stored !== "object") continue;
    if (!fields.has(found.field)) fields.set(found.field, new Map());
    fields.get(found.field).set(found.widget.dict, stored);
  }
  return fields;
}

// The value PDF.js stored last for a field shown by several widgets. They
// hold the same value, as PDF.js copies each change to the others.
function storedValue(stored) {
  let value;
  for (const entry of stored.values()) {
    if ("value" in entry) value = entry.value;
  }
  return value;
}

// Returns whether the value changed.
function setText(field, value) {
  if (typeof value !== "string" || value === (field.getText() ?? "")) return false;
  const maxLength = field.getMaxLength();
  field.setText(maxLength !== undefined ? value.slice(0, maxLength) : value);
  return true;
}

// Check boxes and radio buttons. PDF.js stores true or false for each widget
// it has shown; a widget it hasn't stored keeps the state it had in the file.
// The field's /V becomes the on-state name of the chosen widget, and every
// widget's /AS shows it on or off.
function setButtons(field, stored) {
  const widgets = field.acroField.getWidgets();
  const wasOn = (widget) => {
    const on = widget.getOnValue();
    return on !== undefined && widget.getAppearanceState() === on;
  };
  const chosen =
    widgets.find((widget) => stored.get(widget.dict)?.value === true) ??
    widgets.find((widget) => stored.get(widget.dict)?.value !== false && wasOn(widget));
  const on = chosen?.getOnValue();
  field.acroField.dict.set(name("V"), on ?? OFF);
  for (const widget of widgets) {
    widget.setAppearanceState(on && widget.getOnValue() === on ? on : OFF);
  }
}

// Dropdowns and lists. PDF.js stores the export value of each chosen option,
// which is what /V holds. Returns whether the value changed.
function setChoice(form, field, value) {
  if (value === undefined) return false;
  const wanted = Array.isArray(value) ? value : value === null ? [] : [String(value)];
  const { acroField } = field;
  const current = acroField.getValues().map((v) => v.decodeText());
  if (wanted.length === current.length && wanted.every((v, i) => v === current[i])) return false;
  const values = wanted.map((text) => PDFHexString.fromText(text));
  if (values.length === 0) acroField.dict.delete(name("V"));
  else
    acroField.dict.set(
      name("V"),
      values.length === 1 ? values[0] : acroField.dict.context.obj(values),
    );
  acroField.dict.delete(name("I"));
  form.markFieldAsDirty(field.ref);
  return true;
}

// Whether a text field is one the form works out itself with a calculate
// script, like a total: a /C script in the additional actions of the field,
// a field above it, or one of its widgets. These are the fields the viewer
// lets the reader type in even when they're read-only (see fields.js).
function isWorkedOut(field) {
  if (!(field instanceof PDFTextField)) return false;
  const dicts = field.acroField.getWidgets().map((widget) => widget.dict);
  const seen = new Set();
  let dict = field.acroField.dict;
  // A broken file can make /Parent go round in a loop.
  while (dict instanceof PDFDict && !seen.has(dict)) {
    seen.add(dict);
    dicts.push(dict);
    dict = dict.lookup(name("Parent"));
  }
  return dicts.some((dict) => {
    const actions = dict.lookup(name("AA"));
    return actions instanceof PDFDict && isScript(actions.lookup(name("C")));
  });
}

// Writes the stored values into the fields. Returns the form and the
// references of the fields whose values changed (pdf-lib makes new field
// objects on every getFields() call), or null for a PDF without a form.
//
// Read-only fields keep their values, except those the form works out with
// a script. The copy has no scripts, so nothing would fill those in: they
// get what the reader typed, and stop being read-only so it can be changed.
function fill(doc, values) {
  if (!doc.catalog.getAcroForm()) return null;
  const form = doc.getForm();
  for (const field of form.getFields()) {
    if (field.isReadOnly() && isWorkedOut(field)) field.disableReadOnly();
  }
  const changed = new Set();
  for (const [field, stored] of valuesByField(widgetsByRef(doc, form), values)) {
    if (field.isReadOnly()) continue;
    if (field instanceof PDFTextField) {
      if (setText(field, storedValue(stored))) changed.add(field.ref);
    } else if (field instanceof PDFCheckBox || field instanceof PDFRadioGroup) {
      setButtons(field, stored);
    } else if (field instanceof PDFDropdown || field instanceof PDFOptionList) {
      if (setChoice(form, field, storedValue(stored))) changed.add(field.ref);
    }
  }
  return { form, changed };
}

// The text a field's appearance shows, as pdf-lib draws it.
function shownText(field) {
  if (field instanceof PDFTextField) return [field.getText() ?? ""];
  if (field instanceof PDFDropdown) return field.getSelected();
  if (field instanceof PDFOptionList) return field.getOptions();
  return [];
}

// The text the reader typed or chose that needs the shaped font, as
// [{ text, where }].
function typedToShape(filled, items) {
  const typed = [];
  for (const field of filled ? filled.form.getFields() : []) {
    if (!filled.changed.has(field.ref)) continue;
    for (const text of shownText(field).filter(needsShaping)) {
      typed.push({ text, where: field.getName() });
    }
  }
  for (const item of items) {
    if (item.type === "text" && needsShaping(item.text)) {
      typed.push({ text: item.text, where: `text added on page ${item.page}` });
    }
  }
  return typed;
}

// The writer for text in both fonts, or null when nothing typed needs it.
// getShaper() loads HarfBuzz and the font (see forms/index.jsx). Fields
// nobody changed never make it load: nothing for Hindi is downloaded until
// someone types some. They're drawn with it when it's there anyway.
async function shapedTextWriter(doc, font, filled, items, getShaper) {
  const typed = typedToShape(filled, items);
  if (typed.length === 0) return null;
  // What the reader typed is never left out of the copy: without the shaper,
  // nothing is saved.
  if (!getShaper) throw new FormSaveError(MISSING_HINDI_MESSAGE);
  const shaper = await getShaper();
  const { createTextWriter } = await import("./mixedText.js");
  const writer = createTextWriter(doc, font, shaper);
  const problems = typed.flatMap(({ text, where }) => {
    const missing = [...new Set(writer.missing(text))];
    return missing.length > 0 ? [`${missing.join(" ")} (${where})`] : [];
  });
  if (problems.length > 0) {
    throw new FormSaveError(`Some characters can't be written in a copy: ${problems.join(", ")}.`);
  }
  return writer;
}

// Readers draw each field from its appearance, as NeedAppearances is turned
// off below. Draw the ones that changed, and any that had none: in Helvetica
// by pdf-lib, or in both fonts when their text needs it.
function updateAppearances({ form }, font, writer) {
  for (const field of form.getFields()) {
    if (!field.needsAppearancesUpdate()) continue;
    const texts = shownText(field);
    if (texts.some(needsShaping)) {
      // Without the shaped font, or with characters it doesn't have, a field
      // nobody changed stays as the file had it.
      if (writer && texts.every((text) => writer.missing(text).length === 0)) {
        writer.updateAppearance(form, field);
      }
      continue;
    }
    try {
      field.defaultUpdateAppearances(font);
    } catch {
      // Something pdf-lib can't draw, like a broken default appearance, in a
      // field nobody changed: leave it as the file had it.
    }
  }
}

// Draws the added text and ticks where they were on screen. Their points are
// in the page's own coordinates, and they're turned by the page's rotation so
// they read the right way up when the page is shown rotated.
function drawAdded(doc, items, font, writer) {
  const pages = doc.getPages();
  for (const item of items) {
    const page = pages[item.page - 1];
    if (!page) continue;
    const angle = pageRotation(page.getRotation().angle);
    if (item.type === "text") {
      if (!item.text.trim()) continue;
      const at = { x: item.x, y: item.y, size: item.size };
      if (needsShaping(item.text)) {
        writer.drawText(page, item.text, { ...at, rotate: angle });
      } else {
        page.drawText(item.text, { ...at, font, rotate: degrees(angle), color: rgb(0, 0, 0) });
      }
    } else if (item.type === "tick") {
      page.drawSvgPath(TICK_PATH, {
        x: item.x,
        y: item.y,
        scale: item.size / 16,
        rotate: degrees(angle),
        borderColor: rgb(0, 0, 0),
        borderWidth: TICK_STROKE,
        borderLineCap: LineCapStyle.Round,
      });
    }
  }
}

function isScript(action) {
  return (
    action instanceof PDFDict &&
    (action.lookup(name("S")) === name("JavaScript") || action.has(name("JS")))
  );
}

// Takes script actions out of an action and the actions chained after it
// with /Next. Returns false if the action itself is a script.
function keepWithoutScripts(context, action, seen = new Set()) {
  const dict = context.lookup(action);
  if (!(dict instanceof PDFDict) || seen.has(dict)) return true;
  seen.add(dict);
  if (isScript(dict)) return false;
  const next = dict.get(name("Next"));
  if (next === undefined) return true;
  const chained = context.lookup(next);
  if (chained instanceof PDFArray) {
    const kept = chained.asArray().filter((item) => keepWithoutScripts(context, item, seen));
    if (kept.length > 0) dict.set(name("Next"), context.obj(kept));
    else dict.delete(name("Next"));
  } else if (!keepWithoutScripts(context, next, seen)) {
    dict.delete(name("Next"));
  }
  return true;
}

function cleanDict(context, dict) {
  // /AA holds the actions run on events like opening a page, focusing a
  // field or typing in it; /JavaScript is the document's named scripts.
  dict.delete(name("AA"));
  dict.delete(name("JavaScript"));
  for (const key of ["A", "OpenAction"]) {
    const action = dict.get(name(key));
    if (action !== undefined && !keepWithoutScripts(context, action)) dict.delete(name(key));
  }
}

function visitAll(context, visit) {
  const seen = new Set();
  const walk = (object) => {
    if (object instanceof PDFStream) {
      walk(object.dict);
    } else if (object instanceof PDFDict) {
      if (seen.has(object)) return;
      seen.add(object);
      visit(object);
      for (const [, value] of object.entries()) walk(value);
    } else if (object instanceof PDFArray) {
      for (const item of object.asArray()) walk(item);
    }
  };
  for (const [, object] of context.enumerateIndirectObjects()) walk(object);
}

// Drops the objects nothing points to any more, such as the scripts taken
// out above, so they aren't written into the copy at all.
function dropUnreachable(context) {
  const reached = new Set();
  const pending = Object.values(context.trailerInfo).filter(Boolean);
  while (pending.length > 0) {
    const object = pending.pop();
    if (object instanceof PDFRef) {
      if (reached.has(object)) continue;
      reached.add(object);
      const target = context.lookup(object);
      if (target !== undefined) pending.push(target);
    } else if (object instanceof PDFStream) {
      pending.push(object.dict);
    } else if (object instanceof PDFDict) {
      for (const [, value] of object.entries()) pending.push(value);
    } else if (object instanceof PDFArray) {
      pending.push(...object.asArray());
    }
  }
  for (const [ref] of context.enumerateIndirectObjects()) {
    if (!reached.has(ref)) context.delete(ref);
  }
}

// Removes every script from the copy: field and widget /AA, JavaScript /A
// actions on widgets and links, the AcroForm's calculation order /CO, a
// JavaScript /OpenAction, the document's /AA and named /JavaScript, and the
// XFA form, which carries its own scripts. The AcroForm fields stay, so the
// copy can still be filled in.
export function removeScripts(doc) {
  const { context, catalog } = doc;
  visitAll(context, (dict) => cleanDict(context, dict));
  const acroForm = catalog.lookup(name("AcroForm"));
  if (acroForm instanceof PDFDict) {
    acroForm.delete(name("CO"));
    acroForm.delete(name("XFA"));
    acroForm.set(name("NeedAppearances"), PDFBool.False);
  }
}

// bytes: the PDF as it was opened. values: PDF.js's stored values, a Map
// from annotation id to { value }. items: the added text and ticks (see
// added.js). getShaper: loads the shaper for text the standard font can't
// write, only called when there is some. Returns the bytes of the filled copy.
export async function fillCopy(bytes, values, items = [], { getShaper } = {}) {
  // pdf-lib can't write encrypted files, so they're refused here.
  const doc = await PDFDocument.load(bytes, { updateMetadata: false, ignoreEncryption: true });
  if (doc.isEncrypted) {
    throw new FormSaveError("This PDF is protected, so a filled-in copy can't be saved here.");
  }
  const font = await doc.embedFont(StandardFonts.Helvetica);
  const filled = fill(doc, values ?? new Map());
  const writer = await shapedTextWriter(doc, font, filled, items, getShaper);
  if (filled) updateAppearances(filled, font, writer);
  drawAdded(doc, items, font, writer);
  writer?.finish();
  removeScripts(doc);
  await doc.flush();
  dropUnreachable(doc.context);
  return doc.save({ updateFieldAppearances: false });
}
