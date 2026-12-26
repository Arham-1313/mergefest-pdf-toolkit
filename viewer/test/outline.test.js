import { describe, expect, it } from "vitest";

import { normaliseOutline, openByDefault } from "../src/outline.js";

const dest = [3, { name: "XYZ" }, 0, 700, null];

describe("normaliseOutline", () => {
  it("keeps the entries in order, nested, with an id for each", () => {
    const items = normaliseOutline([
      {
        title: "Mess rules",
        dest,
        items: [
          { title: "Meal timings", dest: "MealTimings", items: [] },
          { title: "Guests", dest, items: [] },
        ],
      },
      { title: "Leave rules", dest, items: [] },
    ]);

    expect(items.map((entry) => [entry.id, entry.title])).toEqual([
      ["1", "Mess rules"],
      ["2", "Leave rules"],
    ]);
    expect(items[0].items.map((entry) => [entry.id, entry.title, entry.dest])).toEqual([
      ["1-1", "Meal timings", "MealTimings"],
      ["1-2", "Guests", dest],
    ]);
  });

  it("cleans titles, and names an entry with none", () => {
    const items = normaliseOutline([
      { title: "  Leave\u0000 rules \n for\tstudents  ", dest },
      { title: "", dest },
      { title: 42, dest },
      { dest },
      { title: "x".repeat(400), dest },
    ]);

    expect(items.map((entry) => entry.title)).toEqual([
      "Leave rules for students",
      "Untitled",
      "Untitled",
      "Untitled",
      `${"x".repeat(299)}…`,
    ]);
  });

  it("keeps an entry whose destination is broken, as text with nowhere to go", () => {
    const items = normaliseOutline([
      { title: "No destination" },
      { title: "A number", dest: 7 },
      { title: "Empty", dest: [] },
      { title: "No type", dest: [3] },
      { title: "Empty name", dest: "" },
      { title: "Good", dest },
    ]);

    expect(items.map((entry) => entry.dest)).toEqual([null, null, null, null, null, dest]);
    expect(items.map((entry) => entry.url)).toEqual([null, null, null, null, null, null]);
  });

  it("follows a website only if it is http, https or mailto", () => {
    const urls = [
      "https://example.com/rules",
      "http://example.com/",
      "mailto:warden@example.com",
      "javascript:alert(1)",
      "data:text/html,<p>hi</p>",
      "file:///etc/passwd",
      "not a url",
    ];
    const items = normaliseOutline(urls.map((url) => ({ title: url, url })));

    expect(items.map((entry) => entry.url)).toEqual([
      "https://example.com/rules",
      "http://example.com/",
      "mailto:warden@example.com",
      null,
      null,
      null,
      null,
    ]);
  });

  it("reads the address PDF.js held back, and prefers a destination in the PDF", () => {
    const items = normaliseOutline([
      { title: "Held back", unsafeUrl: "https://example.com/a" },
      { title: "Both", dest, url: "https://example.com/b" },
    ]);

    expect(items[0].url).toBe("https://example.com/a");
    expect(items[1]).toMatchObject({ dest, url: null });
  });

  it.each([undefined, null, [], {}, "outline", 3, [null, 4, "x"]])(
    "gives nothing to show for %j",
    (raw) => {
      expect(normaliseOutline(raw)).toBeNull();
    },
  );

  it("leaves out entries nested too deep, and entries past the limit", () => {
    let chain = { title: "Bottom", dest, items: [] };
    for (let level = 1; level < 60; level += 1)
      chain = { title: `Level ${level}`, dest, items: [chain] };

    let depth = 0;
    for (let entry = normaliseOutline([chain])[0]; entry; entry = entry.items[0]) depth += 1;
    expect(depth).toBe(12);

    const many = Array.from({ length: 20000 }, (_, i) => ({ title: `Entry ${i}`, dest }));
    expect(normaliseOutline(many)).toHaveLength(5000);
  });

  it("reads 500 entries without a pause", () => {
    // 100 chapters with 4 sections each is 500 entries in all.
    const raw = Array.from({ length: 100 }, (_, i) => ({
      title: `Chapter ${i}`,
      dest,
      items: Array.from({ length: 4 }, (__, j) => ({ title: `Section ${i}.${j}`, dest })),
    }));

    const started = performance.now();
    const items = normaliseOutline(raw);

    expect(items).toHaveLength(100);
    expect(items[99].items).toHaveLength(4);
    expect(performance.now() - started).toBeLessThan(250);
  });
});

describe("openByDefault", () => {
  it("lists the entries that start open and have entries under them", () => {
    const items = normaliseOutline([
      {
        title: "Open",
        dest,
        count: 2,
        items: [{ title: "Closed", dest, count: -1, items: [{ title: "Leaf", dest }] }],
      },
      { title: "Open but empty", dest, count: 1, items: [] },
      { title: "Closed", dest, count: -3, items: [{ title: "Leaf", dest }] },
    ]);

    expect(openByDefault(items)).toEqual(["1"]);
  });
});
