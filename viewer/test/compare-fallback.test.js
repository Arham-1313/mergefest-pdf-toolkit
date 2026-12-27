import { describe, expect, it } from "vitest";

import { diffTokens } from "../src/diff.js";

// Every third line stays identical. Swapping adjacent words in the other two
// lines keeps document similarity high but exceeds the word diff's edit limit.
function makePair(pages, repeatedAnchors = false) {
  const oldTokens = [];
  const newTokens = [];
  for (let page = 1; page <= pages; page += 1) {
    for (let line = 0; line < 30; line += 1) {
      for (let word = 0; word < 10; word += 1) {
        const token = {
          text: repeatedAnchors && line % 3 === 2 ? `unchanged${word}` : `p${page}l${line}w${word}`,
          page,
          pageHeight: 842,
          x: 50 + word * 45,
          y: 120 + line * 18,
          width: 40,
          height: 12,
        };
        oldTokens.push(token);
        const swapped = word % 2 === 0 ? word + 1 : word - 1;
        newTokens.push({
          ...token,
          text: line % 3 === 2 ? token.text : `p${page}l${line}w${swapped}`,
        });
      }
    }
  }
  return { oldTokens, newTokens };
}

function expectSeparateChanges(pages, repeatedAnchors = false) {
  const { oldTokens, newTokens } = makePair(pages, repeatedAnchors);
  const result = diffTokens(oldTokens, newTokens);

  expect(result).toMatchObject({
    status: "ok",
    similarity: 1,
    truncated: true,
    summary: { added: 0, removed: 0, changed: pages * 10 },
  });
  expect(result.changes).toHaveLength(pages * 10);
  for (let i = 0; i < result.changes.length; i += 1) {
    const start = i * 30;
    const end = start + 20;
    expect(result.changes[i]).toEqual({
      id: i + 1,
      type: "changed",
      oldBoxes: oldTokens.slice(start, end),
      newBoxes: newTokens.slice(start, end),
      oldPage: oldTokens[start].page,
      newPage: newTokens[start].page,
    });
  }
}

describe("line-level comparison fallback", () => {
  it("finds separate changed lines and preserves the original boxes after the word diff limit", () => {
    expectSeparateChanges(10);
  });

  it("keeps separate changes when even the line edit limit is exceeded", () => {
    expectSeparateChanges(40, true);
  });

  it("reports inserted and removed lines with boxes only on the correct side", () => {
    const { oldTokens, newTokens } = makePair(10);
    const line = (text, y) => [{ text, page: 11, x: 50, y, width: 50, height: 12 }];
    const first = line("first-anchor", 120);
    const removed = line("removed-row", 140);
    const middle = line("middle-anchor", 160);
    const inserted = line("inserted-row", 180);
    const last = line("last-anchor", 200);
    oldTokens.push(...first, ...removed, ...middle, ...last);
    newTokens.push(...first, ...middle, ...inserted, ...last);

    const result = diffTokens(oldTokens, newTokens);
    expect(result.truncated).toBe(true);
    expect(result.summary).toEqual({ added: 1, removed: 1, changed: 100 });
    expect(result.changes.slice(-2)).toEqual([
      { id: 101, type: "removed", oldBoxes: removed, newBoxes: [], oldPage: 11, newPage: null },
      { id: 102, type: "added", oldBoxes: [], newBoxes: inserted, oldPage: null, newPage: 11 },
    ]);
  });
});
