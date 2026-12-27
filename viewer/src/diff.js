export const SIMILARITY_THRESHOLD = 0.35;
const MERGE_GAP_WORDS = 3;
const MOVED_MIN_WORDS = 5;
const MOVED_JACCARD_THRESHOLD = 0.8;

const STOP_WORDS = new Set([
  "a",
  "an",
  "and",
  "are",
  "as",
  "at",
  "be",
  "by",
  "for",
  "from",
  "in",
  "is",
  "it",
  "of",
  "on",
  "or",
  "that",
  "the",
  "to",
  "will",
  "with",
]);

let measureCtx = null;
function getMeasureContext() {
  if (measureCtx) return measureCtx;
  if (typeof document !== "undefined") {
    const canvas = document.createElement("canvas");
    measureCtx = canvas.getContext("2d");
  }
  return measureCtx;
}

// Measure proportional word x-offset and width within a PDF.js line item.
function measureWordSpan(str, wordStart, wordEnd, totalWidth, fontSize) {
  const ctx = getMeasureContext();
  if (ctx) {
    ctx.font = `${fontSize}px sans-serif`;
    const fullMeasured = ctx.measureText(str).width;
    if (fullMeasured > 0) {
      const scale = totalWidth / fullMeasured;
      const prefixWidth = ctx.measureText(str.slice(0, wordStart)).width * scale;
      const wordWidth = ctx.measureText(str.slice(wordStart, wordEnd)).width * scale;
      return { offsetX: prefixWidth, width: Math.max(wordWidth, 2) };
    }
  }
  const charWidth = totalWidth / str.length;
  return {
    offsetX: wordStart * charWidth,
    width: Math.max((wordEnd - wordStart) * charWidth, 2),
  };
}

// Extract word-level bounding boxes in top-left PDF points (scale = 1).
export function extractPageWordTokens(textContent, pageNumber, pageHeight) {
  const tokens = [];
  for (const item of textContent.items || []) {
    const str = item.str;
    if (!str || !str.trim()) continue;

    const tx = item.transform ? item.transform[4] : 0;
    const ty = item.transform ? item.transform[5] : 0;
    const height =
      (item.transform && Math.hypot(item.transform[2], item.transform[3])) || item.height || 12;
    const totalWidth = item.width || str.length * (height * 0.5);
    const y = pageHeight - ty - height;

    const regex = /\S+/g;
    let match;
    while ((match = regex.exec(str)) !== null) {
      const { offsetX, width } = measureWordSpan(
        str,
        match.index,
        match.index + match[0].length,
        totalWidth,
        height,
      );
      tokens.push({
        text: match[0],
        page: pageNumber,
        pageHeight,
        x: tx + offsetX,
        y,
        width,
        height,
      });
    }
  }
  return tokens;
}
function isNextLine(current, next) {
  if (current.page !== next.page) return true;

  const verticalDifference = Math.abs(current.y - next.y);
  const lineThreshold = Math.max(current.height, next.height) * 0.5;

  return verticalDifference > lineThreshold;
}
const SUSPENDED_HYPHEN_WORDS = new Set(["and", "or"]);
function isHyphenatedLineBreak(current, next) {
  return (
    /[\p{L}\p{N}]-$/u.test(current.text) &&
    /^[\p{L}\p{N}]/u.test(next.text) &&
    !SUSPENDED_HYPHEN_WORDS.has(next.text.toLowerCase()) &&
    isNextLine(current, next)
  );
}
function normalizeHyphenatedTokens(tokens) {
  const normalized = [];

  for (let i = 0; i < tokens.length; i++) {
    const current = tokens[i];
    const next = tokens[i + 1];

    if (next && isHyphenatedLineBreak(current, next)) {
      const head = current.text.slice(0, -1);
      normalized.push({
        ...current,
        text: head + next.text,
        keys: [`${head}-${next.text}`, head + next.text],
        parts: [current, next],
      });
      i++;
    } else {
      normalized.push(current);
    }
  }

  return normalized;
}
// Page numbers change from page to page, so they are ignored when looking for repeated lines.
function repeatKey(text) {
  return text
    .replace(/\bpage\s+\d+(?:\s+of\s+\d+)?\b/gi, "")
    .replace(/\s+/g, " ")
    .trim();
}

function normalizeMarginLine(text) {
  const line = text.replace(/\s+/g, " ").trim();
  // A page reference within an instruction is part of the document.
  return line.replace(/(^|[.!?।|] )page \d+(?: of \d+)?$/i, "$1").trim();
}

// Remove repeated margin lines and standalone page counters.
// Passing extraRepeatedLines lets a 1-page document drop headers/footers that repeat
// in the 2-page version of the same notice.
export function filterRepeatedHeadersFooters(tokens, extraRepeatedLines = null) {
  if (tokens.length === 0) return tokens;

  const lineMap = new Map();
  for (const t of tokens) {
    const h = t.pageHeight || 842;
    const inMargin = t.y < h * 0.12 || t.y > h * 0.88;
    if (!inMargin) continue;
    const key = `${t.page}:${Math.round(t.y / 4)}`;
    if (!lineMap.has(key)) lineMap.set(key, []);
    lineMap.get(key).push(t);
  }

  const textPageCount = new Map();
  const lines = [];
  for (const lineTokens of lineMap.values()) {
    const rawText = lineTokens
      .map((t) => t.text)
      .join(" ")
      .trim();
    const normText = normalizeMarginLine(rawText);
    const key = repeatKey(rawText);
    if (key) {
      const pages = textPageCount.get(key) || new Set();
      pages.add(lineTokens[0].page);
      textPageCount.set(key, pages);
    }
    lines.push({ key, normText, lineTokens, rawText });
  }

  const dropSet = new Set();
  for (const { key, normText, lineTokens, rawText } of lines) {
    const isPageNumberOnly = normText === "";
    const repeatsAcrossPages = key ? (textPageCount.get(key)?.size || 0) >= 2 : false;
    const repeatsInOther = key && extraRepeatedLines ? extraRepeatedLines.has(key) : false;
    if (isPageNumberOnly || repeatsAcrossPages || repeatsInOther) {
      for (const t of lineTokens) dropSet.add(t);
    } else if (normText !== rawText) {
      for (const t of lineTokens.slice(normText.split(" ").length)) dropSet.add(t);
    }
  }

  return dropSet.size === 0 ? tokens : tokens.filter((t) => !dropSet.has(t));
}

function collectRepeatedMarginLines(tokens) {
  const lineMap = new Map();
  for (const t of tokens) {
    const h = t.pageHeight || 842;
    if (t.y >= h * 0.12 && t.y <= h * 0.88) continue;
    const key = `${t.page}:${Math.round(t.y / 4)}`;
    if (!lineMap.has(key)) lineMap.set(key, []);
    lineMap.get(key).push(t);
  }
  const textPages = new Map();
  for (const lineTokens of lineMap.values()) {
    const text = repeatKey(lineTokens.map((t) => t.text).join(" "));
    if (!text) continue;
    const pages = textPages.get(text) || new Set();
    pages.add(lineTokens[0].page);
    textPages.set(text, pages);
  }
  const repeated = new Set();
  for (const [text, pages] of textPages.entries()) {
    if (pages.size >= 2) repeated.add(text);
  }
  return repeated;
}

// Fast content-word overlap check run BEFORE the full Myers diff.
export function contentWordOverlap(oldTokens, newTokens) {
  const toContentSet = (tokens) => {
    const set = new Set();
    for (const t of tokens) {
      const w = t.text.toLowerCase().replace(/^[^\p{L}\p{M}\p{N}_]+|[^\p{L}\p{M}\p{N}_]+$/gu, "");
      if (w.length > 1 && !STOP_WORDS.has(w)) set.add(w);
    }
    return set;
  };

  const oldSet = toContentSet(oldTokens);
  const newSet = toContentSet(newTokens);
  if (oldSet.size === 0 || newSet.size === 0) return 0;

  let shared = 0;
  for (const w of oldSet) {
    if (newSet.has(w)) shared += 1;
  }
  return shared / Math.max(oldSet.size, newSet.size);
}

const MAX_EDIT_DISTANCE = 1500;
function sameWord(a, b) {
  if (!a.keys && !b.keys) return a.text === b.text;
  const aKeys = a.keys || [a.text];
  const bKeys = b.keys || [b.text];
  return aKeys.some((k) => bKeys.includes(k));
}

// Myers O(ND) diff on string arrays, storing only the active window [-d, +d] at each step
// and capping edit distance to bound memory on very different large documents.
function myersDiff(a, b, eq = (x, y) => x === y) {
  const n = a.length;
  const m = b.length;
  const max = n + m;
  if (max === 0) return [];
  const limit = Math.min(max, MAX_EDIT_DISTANCE);

  const v = new Int32Array(2 * limit + 1);
  v.fill(-1);
  const offset = limit;
  v[offset + 1] = 0;
  const trace = [];

  for (let d = 0; d <= limit; d += 1) {
    trace.push(v.slice(offset - d, offset + d + 1));
    for (let k = -d; k <= d; k += 2) {
      let x;
      if (k === -d || (k !== d && v[offset + k - 1] < v[offset + k + 1])) {
        x = v[offset + k + 1];
      } else {
        x = v[offset + k - 1] + 1;
      }
      let y = x - k;
      while (x < n && y < m && eq(a[x], b[y])) {
        x += 1;
        y += 1;
      }
      v[offset + k] = x;
      if (x >= n && y >= m) {
        return backtrack(trace, a, b);
      }
    }
  }
  return null;
}

function backtrack(trace, a, b) {
  let x = a.length;
  let y = b.length;
  const ops = [];

  for (let d = trace.length - 1; d >= 0; d -= 1) {
    const v = trace[d];
    const k = x - y;
    let prevK;
    if (k === -d || (k !== d && v[k - 1 + d] < v[k + 1 + d])) {
      prevK = k + 1;
    } else {
      prevK = k - 1;
    }
    const prevX = v[prevK + d];
    const prevY = prevX - prevK;

    while (x > prevX && y > prevY) {
      x -= 1;
      y -= 1;
      ops.push({ type: "equal", oldIndex: x, newIndex: y });
    }
    if (d > 0) {
      if (x === prevX) {
        y -= 1;
        ops.push({ type: "insert", newIndex: y });
      } else {
        x -= 1;
        ops.push({ type: "delete", oldIndex: x });
      }
    }
  }

  ops.reverse();
  return ops;
}

function boxJaccard(aBoxes, bBoxes) {
  const aSet = new Set(aBoxes.map((b) => b.text.toLowerCase()));
  const bSet = new Set(bBoxes.map((b) => b.text.toLowerCase()));
  let inter = 0;
  for (const w of aSet) {
    if (bSet.has(w)) inter += 1;
  }
  const union = aSet.size + bSet.size - inter;
  return union === 0 ? 0 : inter / union;
}

// Group words in reading order, keeping their original boxes for the highlights.
function groupLines(tokens) {
  const lines = [];
  let boxes = [];
  function flushLine() {
    if (boxes.length > 0) {
      lines.push({ text: boxes.map((box) => box.text).join(" "), boxes });
      boxes = [];
    }
  }

  for (const token of tokens) {
    if (boxes.length > 0 && isNextLine(boxes[boxes.length - 1], token)) flushLine();
    boxes.push(token);
  }
  flushLine();
  return lines;
}

// If even the bounded line diff runs out of edits, pair occurrences of equal
// lines and keep a longest increasing subsequence of their new positions.
// This finds ordered anchors in O(L log L) time and O(L) space, even with repeats.
function orderedLineMatches(oldLines, newLines) {
  const positions = new Map();
  for (let i = 0; i < newLines.length; i += 1) {
    const text = newLines[i].text;
    if (!positions.has(text)) positions.set(text, { indices: [], next: 0 });
    positions.get(text).indices.push(i);
  }

  const matches = [];
  const previous = [];
  const tails = [];
  for (let oldIndex = 0; oldIndex < oldLines.length; oldIndex += 1) {
    const entry = positions.get(oldLines[oldIndex].text);
    if (!entry || entry.next === entry.indices.length) continue;
    const newIndex = entry.indices[entry.next++];

    let low = 0;
    let high = tails.length;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (matches[tails[mid]].newIndex < newIndex) low = mid + 1;
      else high = mid;
    }
    previous.push(low > 0 ? tails[low - 1] : -1);
    tails[low] = matches.length;
    matches.push({ oldIndex, newIndex });
  }

  const ordered = [];
  for (let i = tails.length > 0 ? tails[tails.length - 1] : -1; i >= 0; i = previous[i]) {
    ordered.push(matches[i]);
  }
  return ordered.reverse();
}

function diffLines(oldWords, newWords) {
  const oldLines = groupLines(oldWords);
  const newLines = groupLines(newWords);
  const sameLine = (a, b) => a.text === b.text;

  // Trim whole matching lines rather than the word-level prefix/suffix, so a
  // partially changed line always has all of its original boxes highlighted.
  let prefix = 0;
  while (
    prefix < oldLines.length &&
    prefix < newLines.length &&
    sameLine(oldLines[prefix], newLines[prefix])
  ) {
    prefix += 1;
  }
  let suffix = 0;
  while (
    suffix < oldLines.length - prefix &&
    suffix < newLines.length - prefix &&
    sameLine(oldLines[oldLines.length - 1 - suffix], newLines[newLines.length - 1 - suffix])
  ) {
    suffix += 1;
  }

  const oldMid = oldLines.slice(prefix, oldLines.length - suffix);
  const newMid = newLines.slice(prefix, newLines.length - suffix);
  const ops = myersDiff(oldMid, newMid, sameLine);
  const matches =
    ops === null ? orderedLineMatches(oldMid, newMid) : ops.filter((op) => op.type === "equal");

  const changes = [];
  let oldStart = 0;
  let newStart = 0;
  function addGap(oldEnd, newEnd) {
    if (oldStart === oldEnd && newStart === newEnd) return;
    changes.push({
      oldBoxes: oldMid.slice(oldStart, oldEnd).flatMap((line) => line.boxes),
      newBoxes: newMid.slice(newStart, newEnd).flatMap((line) => line.boxes),
    });
  }
  for (const { oldIndex, newIndex } of matches) {
    addGap(oldIndex, newIndex);
    oldStart = oldIndex + 1;
    newStart = newIndex + 1;
  }
  addGap(oldMid.length, newMid.length);
  return changes;
}

function summarizeChanges(rawChanges, similarity) {
  const changes = [];
  const summary = { added: 0, removed: 0, changed: 0 };
  for (const c of rawChanges) {
    let type = "changed";
    if (c.oldBoxes.length === 0) type = "added";
    else if (c.newBoxes.length === 0) type = "removed";

    summary[type] += 1;
    changes.push({
      id: changes.length + 1,
      type,
      oldBoxes: c.oldBoxes,
      newBoxes: c.newBoxes,
      oldPage: c.oldBoxes[0] ? c.oldBoxes[0].page : null,
      newPage: c.newBoxes[0] ? c.newBoxes[0].page : null,
    });
  }
  return { status: "ok", similarity, changes, summary };
}

export function diffTokens(rawOldTokens, rawNewTokens) {
  const repeated = new Set([
    ...collectRepeatedMarginLines(rawOldTokens),
    ...collectRepeatedMarginLines(rawNewTokens),
  ]);
  const oldWords = filterRepeatedHeadersFooters(rawOldTokens, repeated);
  const newWords = filterRepeatedHeadersFooters(rawNewTokens, repeated);
  const oldTokens = normalizeHyphenatedTokens(oldWords);
  const newTokens = normalizeHyphenatedTokens(newWords);
  if (oldTokens.length === 0 || newTokens.length === 0) {
    return {
      status: "scanned",
      similarity: 0,
      changes: [],
      summary: { added: 0, removed: 0, changed: 0 },
    };
  }

  // Run overlap check BEFORE the full diff so unrelated 50-page PDFs bail out immediately.
  const similarity = contentWordOverlap(oldTokens, newTokens);
  if (similarity < SIMILARITY_THRESHOLD) {
    return {
      status: "unrelated",
      similarity,
      changes: [],
      summary: { added: 0, removed: 0, changed: 0 },
    };
  }

  // Strip common prefix and suffix so typical notices diff in <1ms.
  let prefix = 0;
  while (
    prefix < oldTokens.length &&
    prefix < newTokens.length &&
    sameWord(oldTokens[prefix], newTokens[prefix])
  ) {
    prefix += 1;
  }

  let suffix = 0;
  while (
    suffix < oldTokens.length - prefix &&
    suffix < newTokens.length - prefix &&
    sameWord(oldTokens[oldTokens.length - 1 - suffix], newTokens[newTokens.length - 1 - suffix])
  ) {
    suffix += 1;
  }

  const oldMid = oldTokens.slice(prefix, oldTokens.length - suffix);
  const newMid = newTokens.slice(prefix, newTokens.length - suffix);
  const midOps = myersDiff(oldMid, newMid, sameWord);
  if (midOps === null) {
    return { ...summarizeChanges(diffLines(oldWords, newWords), similarity), truncated: true };
  }

  // Group contiguous edits, merging edits separated by <= MERGE_GAP_WORDS equal words.
  const rawChanges = [];
  let pendingOld = [];
  let pendingNew = [];
  let equalRunOld = [];
  let equalRunNew = [];

  function flushChange() {
    if (pendingOld.length === 0 && pendingNew.length === 0) return;
    rawChanges.push({
      oldBoxes: pendingOld.flatMap((t) => t.parts || [t]),
      newBoxes: pendingNew.flatMap((t) => t.parts || [t]),
    });
    pendingOld = [];
    pendingNew = [];
    equalRunOld = [];
    equalRunNew = [];
  }

  for (const op of midOps) {
    if (op.type === "equal") {
      if (pendingOld.length > 0 || pendingNew.length > 0) {
        equalRunOld.push(oldTokens[prefix + op.oldIndex]);
        equalRunNew.push(newTokens[prefix + op.newIndex]);
        if (equalRunOld.length > MERGE_GAP_WORDS) {
          flushChange();
        }
      }
    } else {
      if (equalRunOld.length > 0) {
        pendingOld.push(...equalRunOld);
        pendingNew.push(...equalRunNew);
        equalRunOld = [];
        equalRunNew = [];
      }
      if (op.type === "delete") {
        pendingOld.push(oldTokens[prefix + op.oldIndex]);
      } else if (op.type === "insert") {
        pendingNew.push(newTokens[prefix + op.newIndex]);
      }
    }
  }
  flushChange();

  // Detect moved paragraphs (a removed block matching an added block) and exclude them.
  const removedBlocks = rawChanges.filter(
    (c) => c.oldBoxes.length >= MOVED_MIN_WORDS && c.newBoxes.length === 0,
  );
  const addedBlocks = rawChanges.filter(
    (c) => c.newBoxes.length >= MOVED_MIN_WORDS && c.oldBoxes.length === 0,
  );
  const movedSet = new Set();
  for (const rem of removedBlocks) {
    for (const add of addedBlocks) {
      if (movedSet.has(add)) continue;
      if (boxJaccard(rem.oldBoxes, add.newBoxes) >= MOVED_JACCARD_THRESHOLD) {
        movedSet.add(rem);
        movedSet.add(add);
        break;
      }
    }
  }

  return summarizeChanges(
    rawChanges.filter((c) => !movedSet.has(c)),
    similarity,
  );
}
