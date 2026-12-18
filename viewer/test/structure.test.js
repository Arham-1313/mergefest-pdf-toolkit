import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cwd } from "node:process";

import { getDocument } from "pdfjs-dist/legacy/build/pdf.mjs";
import { describe, expect, it } from "vitest";

import { applyReadingOrder, readingOrder, taggedStructure } from "../src/structure.js";

// These read the real notices in samples/ with PDF.js, so they check the
// reading order of what's actually in the PDFs, not of made-up items.
async function openSample(name) {
  // Tests run from viewer/, here and in CI.
  const data = new Uint8Array(readFileSync(resolve(cwd(), "../samples", name)));
  return getDocument({ data, verbosity: 0 }).promise;
}

async function pageItems(name, number = 1) {
  const pdf = await openSample(name);
  const { items } = await (await pdf.getPage(number)).getTextContent();
  return items;
}

const textOf = (items, indexes) =>
  indexes
    .map((i) => items[i].str)
    .join("")
    .replace(/\s+/g, " ")
    .trim();

// Lines of a paragraph or list item, with a space where each line ended.
const linesOf = (items, lines) => lines.map((line) => textOf(items, line)).join(" ");

// Each block as one line of text, which makes the expected order easy to read.
function describeBlocks(items, blocks) {
  return blocks.map((block) => {
    if (block.type === "table") {
      return { table: block.rows.map((row) => row.map((cell) => textOf(items, cell))) };
    }
    if (block.type === "list") {
      return { list: block.items.map((lines) => linesOf(items, lines)) };
    }
    const text = linesOf(items, block.lines);
    return block.type === "heading" ? { [`h${block.level}`]: text } : { text };
  });
}

describe("reading order of untagged notices", () => {
  it("finds the exam table, its header row, the headings and the numbered list", async () => {
    const items = await pageItems("exam-schedule-autumn-2026.pdf");
    const blocks = describeBlocks(items, readingOrder(items));

    expect(blocks[0]).toEqual({ h2: "Indian Institute of Technology Roorkee" });
    expect(blocks).toContainEqual({
      h3: "END SEMESTER EXAMINATION SCHEDULE, AUTUMN SEMESTER 2026-27",
    });
    const table = blocks.find((block) => block.table).table;
    expect(table[0]).toEqual(["Date", "Forenoon (09:30-12:30)", "Afternoon (14:30-17:30)"]);
    // Each row can be matched to its headings: one cell per column.
    expect(table[1]).toEqual(["12 Dec 2026", "Slot A1, A2", "Slot B1"]);
    expect(table).toHaveLength(9);
    expect(table.every((row) => row.length === 3)).toBe(true);

    const list = blocks.find((block) => block.list).list;
    expect(list).toHaveLength(5);
    expect(list[0]).toMatch(/^1\. Carry your institute identity card/);
    expect(list[4]).toMatch(/^5\. Seating plans/);
  });

  it("reads a two-column table by rows", async () => {
    const items = await pageItems("hostel-fee-spring-2027.pdf");
    const blocks = describeBlocks(items, readingOrder(items));
    expect(blocks.find((block) => block.table).table).toEqual([
      ["Item", "Amount (Rs.)"],
      ["Hostel seat rent", "12,500"],
      ["Mess advance", "24,000"],
      ["Electricity and water", "3,200"],
      ["Bhawan maintenance", "1,800"],
      ["Total", "41,500"],
    ]);
  });

  it("makes short labels above paragraphs headings", async () => {
    const items = await pageItems("library-rules.pdf");
    const blocks = describeBlocks(items, readingOrder(items));
    const i = blocks.findIndex((block) => block.h4 === "Borrowing");
    expect(i).toBeGreaterThan(0);
    expect(blocks[i + 1].text).toMatch(/^UG students may borrow four books/);
  });

  it("reads a two-column notice left column first, and not as a table", async () => {
    const items = await pageItems("winter-vacation-two-columns.pdf");
    const blocks = describeBlocks(items, readingOrder(items));

    expect(blocks.some((block) => block.table)).toBe(false);
    const text = blocks.map((block) => Object.values(block)[0]).join("\n");
    const leftStart = text.indexOf("Students who are leaving the campus");
    const leftEnd = text.indexOf("so that the mess can plan the number of meals.");
    const rightStart = text.indexOf("The central library, the student activity centre");
    const rightEnd = text.indexOf("will be charged to the student who was allotted it.");
    // Each column is read whole, in one piece: no line from the other side in between.
    expect(leftStart).toBeGreaterThan(-1);
    expect(leftStart).toBeLessThan(leftEnd);
    expect(leftEnd).toBeLessThan(rightStart);
    expect(rightStart).toBeLessThan(rightEnd);
    expect(text.indexOf("We wish everyone a safe journey")).toBeGreaterThan(rightEnd);
  });

  it("doesn't turn two columns of text into a table even with lined-up rows", () => {
    // Two columns of the same paragraph-like text on the same baselines:
    // two cells per line, starting at the same two places on every line.
    const items = [];
    for (let line = 0; line < 6; line++) {
      const y = 700 - line * 14;
      items.push({ str: "x".repeat(40), transform: [11, 0, 0, 11, 60, y], width: 220 });
      items.push({ str: "y".repeat(40), transform: [11, 0, 0, 11, 310, y], width: 220 });
    }
    const blocks = readingOrder(items);
    expect(blocks.map((block) => block.type)).not.toContain("table");
    const order = blocks.flatMap((block) => block.lines.flat()).map((i) => items[i].str[0]);
    expect(order).toEqual([..."xxxxxxyyyyyy"]);
  });

  it("leaves a scanned page with nothing to read", async () => {
    const items = await pageItems("sports-winter-timings-scan.pdf");
    expect(readingOrder(items)).toEqual([]);
  });
});

describe("reading order of a tagged notice", () => {
  it("follows the structure tree: headings, a table and a list", async () => {
    const pdf = await openSample("bhawan-day-tagged.pdf");
    const page = await pdf.getPage(1);
    const tree = taggedStructure(await page.getStructTree());
    const { items } = await page.getTextContent({ includeMarkedContent: true });

    // The text of each marked content id, from the text content.
    const textById = new Map();
    let current = null;
    for (const item of items) {
      if (item.type === "beginMarkedContentProps") current = item.id;
      else if (item.type === "endMarkedContent") current = null;
      else if (current) textById.set(current, (textById.get(current) || "") + item.str);
    }
    const textIn = (node) =>
      node.type === "content"
        ? (textById.get(node.id) || "").trim()
        : node.children.map(textIn).filter(Boolean).join(" ");

    const document = tree.children[0];
    expect(document.children.map((node) => node.type)).toEqual([
      "heading",
      "group",
      "heading",
      "table",
      "heading",
      "list",
      "group",
    ]);
    expect(document.children[0]).toMatchObject({ level: 1 });
    expect(textIn(document.children[0])).toBe("BHAWAN DAY 2026");

    const table = document.children[3];
    expect(table.children).toHaveLength(5);
    expect(table.children[0].children.map((cell) => cell.type)).toEqual(
      Array(3).fill("columnheader"),
    );
    expect(table.children[2].children.map(textIn)).toEqual([
      "17:30",
      "Quiz for first year students",
      "Common room",
    ]);

    const list = document.children[5];
    expect(list.children.map((item) => item.type)).toEqual(Array(3).fill("listitem"));
    expect(textIn(list.children[0])).toBe("1. Guests must leave the bhawan by 22:30.");
  });
});

describe("applyReadingOrder", () => {
  it("moves the same spans into reading order, inside elements that say what they are", () => {
    const container = document.createElement("div");
    const spans = ["Right", "Left", "Heading", "A", "B", "C"].map((text) => {
      const span = document.createElement("span");
      span.textContent = text;
      container.append(span);
      return span;
    });
    const blocks = [
      { type: "heading", level: 2, lines: [[2]] },
      { type: "text", lines: [[1], [0]] },
      {
        type: "table",
        rows: [
          [[3], [4]],
          [[5], []],
        ],
      },
    ];

    applyReadingOrder(container, blocks, spans);

    const heading = container.querySelector('[role="heading"]');
    expect(heading).toHaveAttribute("aria-level", "2");
    expect(heading.firstChild).toBe(spans[2]);
    expect(container.children[1].textContent).toBe("LeftRight");
    expect(container.querySelectorAll('[role="row"]')).toHaveLength(2);
    expect(container.querySelectorAll('[role="columnheader"]')).toHaveLength(2);
    expect(container.querySelector('[role="cell"]').firstChild).toBe(spans[5]);
    // Every span is still there, once.
    expect(container.querySelectorAll("span")).toHaveLength(6);
  });
});
