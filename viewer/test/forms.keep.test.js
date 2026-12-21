import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createKeeper, fieldTypes, validItem, validValue } from "../src/forms/keep.js";

const fieldObjects = new Map([
  ["Name", [{ id: "1R", type: "text" }]],
  ["Hostel", [{ id: "2R", type: "combobox" }]],
  ["Courses", [{ id: "3R", type: "listbox" }]],
  ["Agree", [{ id: "4R", type: "checkbox" }]],
  [
    "Year",
    [
      { id: "5R", type: "radiobutton" },
      { id: "6R", type: "radiobutton" },
    ],
  ],
  ["Submit", [{ id: "7R", type: "button" }]],
]);

// Just enough of PDF.js's annotation storage.
function annotationStorage(entries) {
  const values = new Map(entries.map(([id, value]) => [id, { value }]));
  return { getRawValue: (id) => values.get(id) };
}

function keeper(options = {}) {
  return createKeeper({
    url: "/forms/hostel.pdf",
    fingerprints: ["abc", null],
    pageCount: 2,
    fieldObjects,
    ...options,
  });
}

beforeEach(() => {
  sessionStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("fieldTypes", () => {
  it("reads every widget of every field", () => {
    expect([...fieldTypes(fieldObjects)]).toEqual([
      ["1R", "text"],
      ["2R", "combobox"],
      ["3R", "listbox"],
      ["4R", "checkbox"],
      ["5R", "radiobutton"],
      ["6R", "radiobutton"],
      ["7R", "button"],
    ]);
  });

  it("takes a plain object too, and skips what isn't a widget", () => {
    const types = fieldTypes({ Name: [{ id: "1R", type: "text" }, null, { id: 2 }], Odd: "x" });
    expect([...types]).toEqual([["1R", "text"]]);
    expect(fieldTypes(null).size).toBe(0);
  });
});

describe("validValue", () => {
  it.each([
    ["text", "Ravi", true],
    ["text", "", true],
    ["text", 42, false],
    ["text", null, false],
    ["text", "x".repeat(100001), false],
    ["combobox", "C", true],
    ["combobox", null, false],
    ["combobox", ["C"], false],
    ["listbox", "C", true],
    ["listbox", ["C", "D"], true],
    ["listbox", ["C", 4], false],
    ["listbox", null, false],
    ["checkbox", true, true],
    ["checkbox", "Yes", false],
    ["radiobutton", false, true],
    ["radiobutton", 1, false],
    ["button", "x", false],
    ["signature", "x", false],
  ])("%s with %j: %s", (type, value, valid) => {
    expect(validValue(type, value)).toBe(valid);
  });
});

describe("validItem", () => {
  const tick = { page: 1, type: "tick", x: 10, y: 20, size: 14 };

  it("keeps only the item's own properties", () => {
    expect(validItem({ ...tick, id: "added-9", onclick: "x" }, 2)).toEqual(tick);
    const text = { page: 2, type: "text", x: 0, y: -5, size: 12, text: "रवि" };
    expect(validItem(text, 2)).toEqual(text);
  });

  it.each([
    ["a page past the end", { ...tick, page: 3 }],
    ["page 0", { ...tick, page: 0 }],
    ["a page that isn't a whole number", { ...tick, page: 1.5 }],
    ["a missing x", { ...tick, x: undefined }],
    ["an x far off any page", { ...tick, x: 20000 }],
    ["a string y", { ...tick, y: "20" }],
    ["no size", { ...tick, size: 0 }],
    ["a huge size", { ...tick, size: 5000 }],
    ["an unknown type", { ...tick, type: "image" }],
    ["text that isn't a string", { ...tick, type: "text", text: ["Ravi"] }],
    ["empty text", { ...tick, type: "text", text: "  " }],
    ["null", null],
    ["a string", "tick"],
  ])("drops %s", (_, item) => {
    expect(validItem(item, 2)).toBeNull();
  });
});

describe("createKeeper", () => {
  it("keeps values that fit their fields and brings them back", () => {
    const saved = keeper().save(
      annotationStorage([
        ["1R", "Ravi"],
        ["2R", "C"],
        ["3R", ["C", "D"]],
        ["4R", true],
        ["5R", false],
        ["6R", true],
        ["7R", "pressed"],
        ["8R", "not a field"],
      ]),
      [{ page: 1, type: "text", x: 1, y: 2, size: 12, text: "Kumar", id: "added-1" }],
    );
    expect(saved).toBe(true);

    expect(keeper().open()).toEqual({
      available: true,
      keep: true,
      values: [
        ["1R", "Ravi"],
        ["2R", "C"],
        ["3R", ["C", "D"]],
        ["4R", true],
        ["5R", false],
        ["6R", true],
      ],
      items: [{ page: 1, type: "text", x: 1, y: 2, size: 12, text: "Kumar" }],
    });
  });

  it("keeps each file apart, by address and by the file itself", () => {
    keeper().save(annotationStorage([["1R", "Ravi"]]), []);
    expect(keeper({ url: "/forms/mess.pdf" }).open().values).toEqual([]);
    expect(keeper({ fingerprints: ["abc", "changed"] }).open().values).toEqual([]);
    expect(keeper({ url: `${window.location.origin}/forms/hostel.pdf` }).open().values).toEqual([
      ["1R", "Ravi"],
    ]);
  });

  it("removes the entry when nothing is left to keep", () => {
    keeper().save(annotationStorage([["1R", "Ravi"]]), []);
    expect(sessionStorage).toHaveLength(1);
    keeper().save(annotationStorage([]), [
      { page: 1, type: "text", x: 1, y: 2, size: 12, text: "" },
    ]);
    expect(sessionStorage).toHaveLength(0);
  });

  it("writes nothing once another viewer in the tab turns on Don't keep", () => {
    const other = keeper({ url: "/forms/mess.pdf" });
    other.save(annotationStorage([["1R", "Asha"]]), []);
    const mine = keeper();
    expect(mine.setKeep(false)).toBe(true);

    expect(other.save(annotationStorage([["1R", "Asha Rao"]]), [])).toBe(true);
    expect({ ...sessionStorage }).toEqual({ "pdf-toolkit-form:dont-keep": "1" });
    expect(keeper().open()).toMatchObject({ keep: false, values: [] });

    expect(mine.setKeep(true)).toBe(true);
    expect(sessionStorage).toHaveLength(0);
  });

  it("removes what it can when listing the tab's storage fails part way", () => {
    keeper().save(annotationStorage([["1R", "Ravi"]]), []);
    vi.spyOn(Storage.prototype, "key").mockImplementation(() => {
      throw new Error("broken");
    });
    expect(keeper().setKeep(false)).toBe(true);
  });

  it("says storage isn't there when reading it fails", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("broken");
    });
    expect(keeper().open()).toEqual({ available: true, keep: true, values: [], items: [] });
  });

  it("leaves no older copy behind when a write fails", () => {
    keeper().save(annotationStorage([["1R", "Ravi"]]), []);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    expect(keeper().save(annotationStorage([["1R", "Ravi Kumar"]]), [])).toBe(false);
    vi.restoreAllMocks();
    expect(keeper().open().values).toEqual([]);
  });
});
