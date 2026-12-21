// Keeps what's typed into a form, and the text and ticks added to it, in the
// tab's sessionStorage, so reloading the page by mistake doesn't lose them.
// Nothing here is ever sent anywhere: sessionStorage stays in this browser
// tab, and the browser empties it when the tab is closed.
//
// "Don't keep on this computer" is for the whole tab: it removes every form
// kept in it, and nothing more is written until it's turned off. Only that
// choice is stored, never what was typed.
//
// Storage can be blocked (a sandboxed frame, storage turned off), full, or
// edited by hand, so every use of it is guarded and everything read back is
// checked against the form. None of it can stop the viewer: a form that can't
// be kept is filled in as usual, and anything that doesn't fit is left out.

import { isEmpty } from "./added.js";

const PREFIX = "pdf-toolkit-form:";
const DONT_KEEP = `${PREFIX}dont-keep`;
const VERSION = 1;

// Far more than a real form needs, so nothing typed is cut short, but an
// edited entry can't hand the viewer a huge amount of work.
const MAX_TEXT = 100000;
const MAX_OPTIONS = 1000;
const MAX_ITEMS = 1000;
// A PDF page is at most 200 inches (14,400 points) wide or high.
const MAX_POINT = 14400;
const MAX_SIZE = 1000;

function sessionStore() {
  try {
    return window.sessionStorage ?? null;
  } catch {
    // A sandboxed frame or storage turned off can throw just for asking.
    return null;
  }
}

function read(storage, key) {
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function write(storage, key, value) {
  try {
    storage.setItem(key, value);
    return true;
  } catch {
    // Full, or blocked. Don't leave an older copy behind to come back later.
    remove(storage, key);
    return false;
  }
}

function remove(storage, key) {
  try {
    storage.removeItem(key);
  } catch {
    // Nothing more can be done.
  }
}

// A short key for the file's address. The address itself could be long (a
// data: URL, say), and a relative one is made absolute so two pages using the
// same relative name don't share one entry.
function keyFor(url) {
  let address = String(url ?? "");
  try {
    address = new URL(address, window.location.href).href;
  } catch {
    // Keep it as it was given.
  }
  let hash = 0x811c9dc5;
  for (let i = 0; i < address.length; i += 1) {
    hash = Math.imul(hash ^ address.charCodeAt(i), 0x01000193);
  }
  return `${PREFIX}${(hash >>> 0).toString(36)}-${address.length.toString(36)}`;
}

// Each widget's id and its field's type ("text", "checkbox", "radiobutton",
// "combobox", "listbox"...), from PDF.js's getFieldObjects().
export function fieldTypes(fieldObjects) {
  const types = new Map();
  if (!fieldObjects) return types;
  const fields = fieldObjects instanceof Map ? fieldObjects.values() : Object.values(fieldObjects);
  for (const widgets of fields) {
    if (!Array.isArray(widgets)) continue;
    for (const widget of widgets) {
      if (typeof widget?.id === "string" && typeof widget.type === "string")
        types.set(widget.id, widget.type);
    }
  }
  return types;
}

const isText = (value) => typeof value === "string" && value.length <= MAX_TEXT;

// Whether value is one PDF.js would store for a field of this type. Choices
// are never null here: PDF.js can't show a stored null.
export function validValue(type, value) {
  switch (type) {
    case "text":
    case "combobox":
      return isText(value);
    case "checkbox":
    case "radiobutton":
      return typeof value === "boolean";
    case "listbox":
      return (
        isText(value) ||
        (Array.isArray(value) && value.length <= MAX_OPTIONS && value.every(isText))
      );
    default:
      return false;
  }
}

const isPoint = (value) => Number.isFinite(value) && Math.abs(value) <= MAX_POINT;

// A clean copy of an added item, or null if it isn't one. Ids are left out:
// the form gives restored items new ones.
export function validItem(item, pageCount) {
  if (!item || typeof item !== "object") return null;
  const { page, type, x, y, size, text } = item;
  if (!Number.isInteger(page) || page < 1 || page > pageCount) return null;
  if (!isPoint(x) || !isPoint(y)) return null;
  if (!Number.isFinite(size) || size <= 0 || size > MAX_SIZE) return null;
  if (type === "tick") return { page, type, x, y, size };
  if (type === "text" && isText(text) && text.trim() !== "")
    return { page, type, x, y, size, text };
  return null;
}

// What the form keeps for one file: { available, keep, values, items }.
// available is false when the tab's storage can't be used at all. values are
// [widget id, value] pairs for annotation storage, and items are the added
// text and ticks, both checked against the form.
export function createKeeper({ url, fingerprints, pageCount, fieldObjects }) {
  const storage = sessionStore();
  const key = keyFor(url);
  // Says which file the values are for: the same address can serve a new
  // version of a form, whose fields may not match.
  const file = JSON.stringify(fingerprints ?? null);
  const types = fieldTypes(fieldObjects);

  function dontKeep() {
    return Boolean(storage) && read(storage, DONT_KEEP) === "1";
  }

  function load() {
    const nothing = { values: [], items: [] };
    const text = storage ? read(storage, key) : null;
    if (!text) return nothing;
    let record;
    try {
      record = JSON.parse(text);
    } catch {
      return nothing;
    }
    if (!record || record.v !== VERSION || record.file !== file) return nothing;
    const values = Array.isArray(record.values) ? record.values : [];
    const items = Array.isArray(record.items) ? record.items.slice(0, MAX_ITEMS) : [];
    return {
      values: values.filter(
        (pair) =>
          Array.isArray(pair) &&
          pair.length === 2 &&
          types.has(pair[0]) &&
          validValue(types.get(pair[0]), pair[1]),
      ),
      items: items.map((item) => validItem(item, pageCount)).filter(Boolean),
    };
  }

  return {
    // What was kept for this file in this tab, if anything.
    open() {
      if (!storage) return { available: false, keep: true, values: [], items: [] };
      if (dontKeep()) {
        remove(storage, key);
        return { available: true, keep: false, values: [], items: [] };
      }
      return { available: true, keep: true, ...load() };
    },

    // Keeps the field values (from annotation storage) and the added items.
    // Returns false if they couldn't be kept. With "Don't keep on this
    // computer" on, perhaps by another viewer in the tab, nothing is written.
    save(annotationStorage, items) {
      if (!storage) return false;
      if (dontKeep()) return true;
      const values = [];
      for (const [id, type] of types) {
        const value = annotationStorage.getRawValue(id)?.value;
        if (validValue(type, value)) values.push([id, value]);
      }
      const kept = items
        .filter((item) => !isEmpty(item))
        .map((item) => validItem(item, pageCount))
        .filter(Boolean);
      if (values.length === 0 && kept.length === 0) {
        remove(storage, key);
        return true;
      }
      return write(storage, key, JSON.stringify({ v: VERSION, file, values, items: kept }));
    },

    // Turns "Don't keep on this computer" off (keep) or on, for the tab. On
    // removes every form kept in the tab. Returns false if storage failed.
    setKeep(keep) {
      if (!storage) return false;
      if (keep) {
        remove(storage, DONT_KEEP);
        return read(storage, DONT_KEEP) === null;
      }
      const ok = write(storage, DONT_KEEP, "1");
      for (const name of keptForms(storage)) remove(storage, name);
      return ok;
    },

    // Removes what was kept for this file.
    forget() {
      if (storage) remove(storage, key);
    },
  };
}

function keptForms(storage) {
  const names = [];
  try {
    for (let i = 0; i < storage.length; i += 1) {
      const name = storage.key(i);
      if (name?.startsWith(PREFIX) && name !== DONT_KEEP) names.push(name);
    }
  } catch {
    // What could be listed is removed.
  }
  return names;
}
