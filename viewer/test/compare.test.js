import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import * as pdfjsLib from "pdfjs-dist/legacy/build/pdf.mjs";
import { describe, expect, it } from "vitest";

import {
  contentWordOverlap,
  diffTokens,
  extractPageWordTokens,
  filterRepeatedHeadersFooters,
} from "../src/diff.js";

function makeTokens(text, page = 1) {
  return text
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((word, idx) => ({
      text: word,
      page,
      x: 50 + (idx % 10) * 45,
      y: 100 + Math.floor(idx / 10) * 18,
      width: word.length * 6,
      height: 12,
    }));
}

describe("extractPageWordTokens", () => {
  it("splits multi-word PDF.js items into individual word bounding boxes", () => {
    const textContent = {
      items: [
        { str: "Hostel fee", transform: [1, 0, 0, 1, 100, 700], width: 60, height: 12 },
        { str: "   ", transform: [1, 0, 0, 1, 160, 700], width: 10, height: 12 },
      ],
    };

    const tokens = extractPageWordTokens(textContent, 1, 842);

    expect(tokens).toHaveLength(2);
    expect(tokens[0]).toMatchObject({ text: "Hostel", page: 1, x: 100 });
    expect(tokens[1]).toMatchObject({ text: "fee", page: 1 });
    expect(tokens[1].x).toBeGreaterThan(tokens[0].x);
  });
});

describe("diffTokens on the 5 synthetic notice pairs", () => {
  it("1. date-change: finds 1 real change and 0 false positives", () => {
    const oldT = makeTokens(
      "Office of the Chief Warden No. CW/FEE/2026/77 Dated: 1 December 2026 " +
        "All residents must pay the hostel and mess fee online by 20 December 2026. " +
        "Late payments will attract a fine of Rs. 100 per day.",
    );
    const newT = makeTokens(
      "Office of the Chief Warden No. CW/FEE/2026/77 Dated: 1 December 2026 " +
        "All residents must pay the hostel and mess fee online by 24 December 2026. " +
        "Late payments will attract a fine of Rs. 100 per day.",
    );

    const res = diffTokens(oldT, newT);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(1);
    expect(res.changes[0].type).toBe("changed");
    expect(res.changes[0].oldBoxes.map((b) => b.text)).toEqual(["20"]);
    expect(res.changes[0].newBoxes.map((b) => b.text)).toEqual(["24"]);
  });

  it("2. table-row-change: finds 1 real change and 0 false positives", () => {
    const oldT = makeTokens(
      "Revised hostel and mess charges Item Amount Hostel seat rent 12,500 " +
        "Mess advance 24,000 Electricity and water 3,200",
    );
    const newT = makeTokens(
      "Revised hostel and mess charges Item Amount Hostel seat rent 12,500 " +
        "Mess advance 26,500 Electricity and water 3,200",
    );

    const res = diffTokens(oldT, newT);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(1);
    expect(res.changes[0].type).toBe("changed");
    expect(res.changes[0].oldBoxes.map((b) => b.text)).toEqual(["24,000"]);
    expect(res.changes[0].newBoxes.map((b) => b.text)).toEqual(["26,500"]);
  });

  it("3. removed-paragraph: finds 1 removed change and 0 false positives", () => {
    const oldT = makeTokens(
      "Reading hall rules The ground floor reading hall is open round the clock. " +
        "External visitors are not permitted inside the reading hall after 20:00. " +
        "Silence must be kept in all reading halls at all times.",
    );
    const newT = makeTokens(
      "Reading hall rules The ground floor reading hall is open round the clock. " +
        "Silence must be kept in all reading halls at all times.",
    );

    const res = diffTokens(oldT, newT);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(1);
    expect(res.changes[0].type).toBe("removed");
  });

  it("4. moved-text: paragraph shifted to page 2 produces 0 changes and 0 false positives", () => {
    const oldT = [
      ...makeTokens("Students must verify their registered courses on the portal.", 1),
      ...makeTokens("Any discrepancy must be reported to the department office.", 1),
    ];
    const newT = [
      ...makeTokens("Students must verify their registered courses on the portal.", 1),
      ...makeTokens("Any discrepancy must be reported to the department office.", 2),
    ];

    const res = diffTokens(oldT, newT);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(0);
  });

  it("5. no-change: identical notices produce 0 changes", () => {
    const tokens = makeTokens("End semester examination schedule autumn 2026-27");
    const res = diffTokens(tokens, tokens);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(0);
  });
});

describe("diffTokens edge cases and 50-page performance", () => {
  it("flags scanned PDFs when either side has no selectable text", () => {
    expect(diffTokens([], makeTokens("Some text")).status).toBe("scanned");
    expect(diffTokens(makeTokens("Some text"), []).status).toBe("scanned");
  });

  it("flags unrelated documents when similarity is below threshold", () => {
    const a = makeTokens("alpha beta gamma delta epsilon zeta eta theta");
    const b = makeTokens("one two three four five six seven eight");
    expect(contentWordOverlap(a, b)).toBe(0);
    expect(diffTokens(a, b).status).toBe("unrelated");
  });

  it("filters repeated headers and Page X of Y footers", () => {
    const tokens = [
      { text: "Indian", page: 1, pageHeight: 842, x: 50, y: 20, width: 30, height: 12 },
      { text: "Institute", page: 1, pageHeight: 842, x: 90, y: 20, width: 40, height: 12 },
      { text: "Body1", page: 1, pageHeight: 842, x: 50, y: 300, width: 40, height: 12 },
      { text: "Page", page: 1, pageHeight: 842, x: 50, y: 800, width: 25, height: 10 },
      { text: "1", page: 1, pageHeight: 842, x: 80, y: 800, width: 10, height: 10 },
      { text: "of", page: 1, pageHeight: 842, x: 95, y: 800, width: 15, height: 10 },
      { text: "2", page: 1, pageHeight: 842, x: 115, y: 800, width: 10, height: 10 },
      { text: "Indian", page: 2, pageHeight: 842, x: 50, y: 20, width: 30, height: 12 },
      { text: "Institute", page: 2, pageHeight: 842, x: 90, y: 20, width: 40, height: 12 },
      { text: "Body2", page: 2, pageHeight: 842, x: 50, y: 300, width: 40, height: 12 },
    ];
    const filtered = filterRepeatedHeadersFooters(tokens);
    expect(filtered.map((t) => t.text)).toEqual(["Body1", "Body2"]);
  });

  it("merges nearby changes separated by common words into one change", () => {
    const oldT = makeTokens("Notice that the old deadline is 10 December for all students.");
    const newT = makeTokens("Notice that the new deadline is 15 December for all students.");
    const res = diffTokens(oldT, newT);
    expect(res.changes).toHaveLength(1);
  });

  it("treats a moved paragraph as 0 changes", () => {
    const paraA = "Students must carry their institute identity card to every examination.";
    const paraB = "Mobile phones and smart watches are strictly prohibited inside the hall.";
    const oldT = makeTokens(`${paraA} ${paraB}`);
    const newT = makeTokens(`${paraB} ${paraA}`);
    const res = diffTokens(oldT, newT);
    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(0);
  });

  it("diffs two 50-page documents (~15,000 words) quickly without timing out", () => {
    const pageWords = Array.from({ length: 300 }, (_, i) => `word${i}`).join(" ");
    const oldTokens = [];
    const newTokens = [];
    for (let p = 1; p <= 50; p += 1) {
      oldTokens.push(...makeTokens(pageWords, p));
      newTokens.push(...makeTokens(pageWords, p));
    }
    // Introduce 3 changes across pages 5, 25, and 45.
    newTokens[5 * 300 + 10] = { ...newTokens[5 * 300 + 10], text: "UPDATED_DATE" };
    newTokens[25 * 300 + 50] = { ...newTokens[25 * 300 + 50], text: "UPDATED_FEE" };
    newTokens[45 * 300 + 99] = { ...newTokens[45 * 300 + 99], text: "UPDATED_ROOM" };

    const start = performance.now();
    const res = diffTokens(oldTokens, newTokens);
    const elapsedMs = performance.now() - start;

    expect(res.status).toBe("ok");
    expect(res.changes).toHaveLength(3);
    expect(elapsedMs).toBeLessThan(500);
  });
});

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SAMPLES_DIR = path.resolve(__dirname, "../../samples");
const manifest = JSON.parse(
  fs.readFileSync(path.join(SAMPLES_DIR, "compare/manifest.json"), "utf8"),
);

async function extractPdfTokens(relPath) {
  const data = new Uint8Array(fs.readFileSync(path.join(SAMPLES_DIR, relPath)));
  const task = pdfjsLib.getDocument({ data, verbosity: 0 });
  const pdf = await task.promise;
  try {
    const tokens = [];
    for (let i = 1; i <= pdf.numPages; i += 1) {
      const page = await pdf.getPage(i);
      const viewport = page.getViewport({ scale: 1 });
      const textContent = await page.getTextContent();
      tokens.push(...extractPageWordTokens(textContent, i, viewport.height));
    }
    return tokens;
  } finally {
    await task.destroy();
  }
}

describe("diffTokens on real PDFs in samples/compare/", () => {
  for (const entry of manifest) {
    it(`${entry.id}: matches manifest expectedChanges (${entry.expectedChanges})`, async () => {
      const [oldTokens, newTokens] = await Promise.all([
        extractPdfTokens(entry.oldFile),
        extractPdfTokens(entry.newFile),
      ]);
      const res = diffTokens(oldTokens, newTokens);
      expect(res.status).toBe("ok");
      expect(res.changes).toHaveLength(entry.expectedChanges);
    });
  }
});
