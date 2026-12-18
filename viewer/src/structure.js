// Works out the reading order of a page and the headings, lists and tables in
// it, so a screen reader can read the text layer properly.
//
// Tagged PDFs say this themselves in their structure tree. Most of our
// notices aren't tagged, so for those it's guessed from where the text is.
// When unsure it leaves text as plain text: a wrong table is worse for a
// screen reader user than no table.
//
// Everything here works on PDF.js text content items (getTextContent), and
// refers to them by index. Those indexes are also the indexes of the spans
// in TextLayer's textDivs, which is how the spans are found again.

// Two items on the same line have baselines closer than this, times the font size.
const SAME_LINE = 0.35;
// A gap wider than this, times the font size, splits a line into separate cells.
const CELL_GAP = 1.5;
// A column of a table lines up within this, times the font size.
const COLUMN_TOLERANCE = 1;
// Lines further apart than this, times the font size, start a new paragraph.
const PARAGRAPH_GAP = 1.9;
// A line at least this much bigger than the usual text is a heading.
const HEADING_SIZE = 1.15;
// The left cells of a two-column table fill at most this much of the space
// before the second column.
const SPARSE_FILL = 0.6;

const LIST_MARKER = /^(?:[•◦▪●■–\-*]|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)])(?:\s|$)/i;

/**
 * The reading order of an untagged page, as blocks:
 *   { type: "heading", level, lines }
 *   { type: "text", lines }
 *   { type: "list", items: [lines, ...] }
 *   { type: "table", rows: [[cell, ...], ...] }   (the first row is the header)
 * where a line or a cell is a list of item indexes, in order.
 */
export function readingOrder(items) {
  const lines = groupLines(items);
  const regions = findTables(lines);
  const blocks = [];
  for (const region of regions) {
    if (region.table) {
      blocks.push({ type: "table", rows: region.table });
    } else {
      blocks.push(...textBlocks(orderColumns(region.lines)));
    }
  }
  return markHeadings(blocks);
}

// ---------------------------------------------------------------- lines

function glyphOf(item, index) {
  const [a, b, c, d, x, y] = item.transform;
  const size = Math.hypot(c, d) || Math.hypot(a, b) || item.height || 1;
  return { index, str: item.str, x, y, size, end: x + (item.width || 0) };
}

/** Items on the same baseline, top to bottom, each split into cells by wide gaps. */
export function groupLines(items) {
  const glyphs = [];
  items.forEach((item, index) => {
    // Empty items only mark line ends; TextLayer doesn't put them on the page.
    if (typeof item.str === "string" && item.str !== "") glyphs.push(glyphOf(item, index));
  });
  // PDF coordinates go up, so the top of the page has the biggest y.
  glyphs.sort((p, q) => q.y - p.y || p.x - q.x);

  const lines = [];
  for (const glyph of glyphs) {
    const line = lines[lines.length - 1];
    if (line && Math.abs(line.y - glyph.y) <= SAME_LINE * Math.min(line.size, glyph.size)) {
      line.glyphs.push(glyph);
      line.size = Math.max(line.size, glyph.size);
    } else {
      lines.push({ y: glyph.y, size: glyph.size, glyphs: [glyph] });
    }
  }
  return lines.map(finishLine).filter((line) => line.cells.length > 0);
}

function finishLine(line) {
  line.glyphs.sort((p, q) => p.x - q.x);
  // Runs of spaces fill the gaps between cells. They don't count when
  // measuring gaps, and go with the cell before them.
  const cells = [];
  let cell = null;
  for (const glyph of line.glyphs) {
    const blank = glyph.str.trim() === "";
    if (blank) {
      if (cell) cell.indexes.push(glyph.index);
      continue;
    }
    if (!cell || glyph.x - cell.end > CELL_GAP * line.size) {
      cell = { x: glyph.x, end: glyph.end, indexes: [] };
      cells.push(cell);
    }
    cell.indexes.push(glyph.index);
    cell.end = Math.max(cell.end, glyph.end);
  }
  // Spaces before the first real text still need a place in the order.
  const leading = line.glyphs.filter((g) => g.str.trim() === "" && (!cells[0] || g.x < cells[0].x));
  if (cells[0]) cells[0].indexes.unshift(...leading.map((g) => g.index));
  const text = line.glyphs.map((g) => g.str).join("");
  return {
    y: line.y,
    size: line.size,
    x: cells[0] ? cells[0].x : 0,
    end: cells.reduce((max, c) => Math.max(max, c.end), 0),
    cells,
    text: text.trim(),
    chars: text.replace(/\s/g, "").length,
  };
}

const indexesOf = (cells) => cells.flatMap((cell) => cell.indexes);

// ---------------------------------------------------------------- tables

function matchColumn(columns, cell, tolerance) {
  let best = -1;
  columns.forEach((x, i) => {
    if (
      Math.abs(cell.x - x) <= tolerance &&
      (best === -1 || Math.abs(cell.x - x) < Math.abs(cell.x - columns[best]))
    ) {
      best = i;
    }
  });
  return best;
}

/**
 * Splits the lines into tables and the text around them. A table is at
 * least three rows whose cells start at the same three or more places.
 * Two columns of text never qualify, which is on purpose: a two-column
 * notice must not be read as a table.
 */
export function findTables(lines) {
  const regions = [];
  let text = [];
  let i = 0;
  while (i < lines.length) {
    const table = tableAt(lines, i);
    if (table) {
      if (text.length) regions.push({ lines: text });
      text = [];
      regions.push({ table: table.rows });
      i = table.next;
    } else {
      text.push(lines[i]);
      i += 1;
    }
  }
  if (text.length) regions.push({ lines: text });
  return regions;
}

// In a two-column table the left cells are short, leaving a wide gap before
// the second column. In two columns of text the left lines run almost up to
// the gutter. This tells them apart.
function isSparsePair(line, columns) {
  return line.cells[0].end - line.cells[0].x <= SPARSE_FILL * (columns[1] - columns[0]);
}

function tableAt(lines, start) {
  const head = lines[start];
  if (head.cells.length < 2) return null;
  const columns = head.cells.map((cell) => cell.x);
  const pair = columns.length === 2;
  if (pair && !isSparsePair(head, columns)) return null;
  const tolerance = COLUMN_TOLERANCE * head.size;
  const rows = [head];
  let previous = head;
  let i = start + 1;
  for (; i < lines.length; i++) {
    const line = lines[i];
    if (previous.y - line.y > 3 * Math.max(previous.size, line.size)) break;
    const matched = line.cells.map((cell) => matchColumn(columns, cell, tolerance));
    if (matched.some((column) => column === -1)) break;
    if (pair && (line.cells.length !== 2 || !isSparsePair(line, columns))) break;
    if (line.cells.length >= 2) {
      rows.push(line);
    } else {
      // One cell under the row above: text that wrapped inside a cell.
      const last = rows[rows.length - 1];
      if (last === head || previous.y - line.y > 1.6 * line.size) break;
      last.continuation = (last.continuation || []).concat([
        { column: matched[0], cell: line.cells[0] },
      ]);
    }
    previous = line;
  }
  if (rows.length < 3) return null;
  return {
    next: i,
    rows: rows.map((row) => {
      const cells = columns.map(() => []);
      for (const cell of row.cells)
        cells[matchColumn(columns, cell, tolerance)].push(...cell.indexes);
      for (const { column, cell } of row.continuation || []) cells[column].push(...cell.indexes);
      return cells;
    }),
  };
}

// ---------------------------------------------------------------- columns

/**
 * Text set in two columns, left column first. Lines that run across the
 * gutter (a title, say) stay where they are and split the page into parts
 * that are each read left column then right.
 */
export function orderColumns(lines) {
  const gutter = findGutter(lines);
  if (!gutter) return lines;

  const side = (cell) => {
    if (cell.end <= gutter.from + 1) return "left";
    if (cell.x >= gutter.to - 1) return "right";
    return "across";
  };
  const ordered = [];
  let left = [];
  let right = [];
  const flush = () => {
    ordered.push(...left, ...right);
    left = [];
    right = [];
  };
  for (const line of lines) {
    const sides = line.cells.map(side);
    if (sides.includes("across")) {
      flush();
      ordered.push(line);
      continue;
    }
    const leftCells = line.cells.filter((_, k) => sides[k] === "left");
    const rightCells = line.cells.filter((_, k) => sides[k] === "right");
    if (leftCells.length) left.push(partOf(line, leftCells));
    if (rightCells.length) right.push(partOf(line, rightCells));
  }
  flush();
  return ordered;
}

function partOf(line, cells) {
  return {
    ...line,
    cells,
    x: cells[0].x,
    end: cells[cells.length - 1].end,
  };
}

// The empty strip down the page between two columns, if there is one. At
// least three lines must have text on both sides of it.
function findGutter(lines) {
  const gaps = [];
  for (const line of lines) {
    for (let k = 1; k < line.cells.length; k++) {
      gaps.push({ from: line.cells[k - 1].end, to: line.cells[k].x });
    }
  }
  let best = null;
  for (const gap of gaps) {
    const middle = (gap.from + gap.to) / 2;
    const sharing = gaps.filter((other) => other.from <= middle && other.to >= middle);
    if (!best || sharing.length > best.sharing.length) best = { sharing };
  }
  if (!best || best.sharing.length < 3) return null;
  const from = Math.max(...best.sharing.map((gap) => gap.from));
  const to = Math.min(...best.sharing.map((gap) => gap.to));
  return from < to ? { from, to } : null;
}

// ---------------------------------------------------------------- blocks

function textBlocks(lines) {
  const blocks = [];
  let block = null;
  let previous = null;
  for (const line of lines) {
    const indexes = indexesOf(line.cells);
    const startsItem = LIST_MARKER.test(line.text);
    const farFromPrevious =
      !previous ||
      previous.y - line.y > PARAGRAPH_GAP * Math.max(line.size, previous.size) ||
      line.y > previous.y; // back to the top: the next column
    const resized = previous && Math.abs(previous.size - line.size) > 0.5;

    if (startsItem) {
      if (!block || block.type !== "list" || (farFromPrevious && previous && line.y > previous.y)) {
        block = { type: "list", items: [], size: line.size, marker: line.x };
        blocks.push(block);
      }
      block.items.push([indexes]);
    } else if (
      block &&
      block.type === "list" &&
      !farFromPrevious &&
      line.x > block.marker + 0.5 * line.size
    ) {
      // A list item that wrapped onto the next line.
      block.items[block.items.length - 1].push(indexes);
    } else if (!block || block.type !== "text" || farFromPrevious || resized) {
      block = { type: "text", lines: [indexes], meta: [line] };
      blocks.push(block);
    } else {
      block.lines.push(indexes);
      block.meta.push(line);
    }
    previous = line;
  }
  return blocks.flatMap(splitLabel);
}

// "Borrowing" on its own line, then a paragraph starting under it: the short
// line is a heading for the paragraph, even when it isn't any bigger.
function splitLabel(block) {
  if (block.type !== "text" || block.lines.length < 2) return [block];
  const [label, next] = block.meta;
  const words = label.text.split(/\s+/).length;
  const isLabel =
    words <= 6 &&
    !/[.,:;!?]$/.test(label.text) &&
    Math.abs(label.x - next.x) <= label.size &&
    next.end - next.x >= 2.5 * (label.end - label.x);
  if (!isLabel) return [block];
  return [
    { type: "text", lines: [block.lines[0]], meta: [label], label: true },
    { type: "text", lines: block.lines.slice(1), meta: block.meta.slice(1) },
  ];
}

function median(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}

const isShoutedTitle = (text) => {
  const letters = text.replace(/[^A-Za-z]/g, "");
  return letters.length >= 8 && letters === letters.toUpperCase() && text.length <= 100;
};

// One-line text blocks that are bigger than the usual text, or written in
// capitals on their own, are headings. Bigger means a higher level.
function markHeadings(blocks) {
  const sizes = [];
  for (const block of blocks) {
    if (block.type !== "text") continue;
    for (const line of block.meta) for (let n = 0; n < line.chars; n++) sizes.push(line.size);
  }
  const body = median(sizes);
  const isBig = (block) => block.meta[0].size >= HEADING_SIZE * body;
  const isHeading = (block) => {
    if (block.type !== "text" || block.lines.length > 2) return false;
    if (isBig(block)) return true;
    return block.lines.length === 1 && (block.label || isShoutedTitle(block.meta[0].text));
  };
  const headingSizes = [
    ...new Set(blocks.filter(isHeading).map((block) => Math.round(block.meta[0].size))),
  ].sort((a, b) => b - a);
  // Labels sit under the capitalised headings of the same size.
  const hasShouted = blocks.some((b) => isHeading(b) && !b.label && !isBig(b));
  return blocks.map((block) => {
    if (isHeading(block)) {
      // Level 1 is left for the notice's own title, which names the viewer.
      const rank = headingSizes.indexOf(Math.round(block.meta[0].size));
      const extra = block.label && hasShouted ? 1 : 0;
      return { type: "heading", level: Math.min(2 + rank + extra, 4), lines: block.lines };
    }
    if (block.type === "text") return { type: "text", lines: block.lines };
    return block;
  });
}

// ---------------------------------------------------------------- tagged

const HEADING_ROLE = /^H([1-6])?$/;

/**
 * Blocks for a tagged PDF, from PDF.js's getStructTree(). Leaves refer to
 * marked content by id instead of to items: { type: "content", id }.
 */
export function taggedStructure(node) {
  if (!node) return null;
  if (node.type === "content") return { type: "content", id: node.id };
  if (!node.role && !node.children) return null;
  const children = (node.children || []).map(taggedStructure).filter(Boolean);
  const role = node.role || "";
  const heading = HEADING_ROLE.exec(role);
  if (heading) return { type: "heading", level: Number(heading[1] || 2), children };
  switch (role) {
    case "L":
      return { type: "list", children };
    case "LI":
      return { type: "listitem", children };
    case "Table":
      return { type: "table", children };
    case "TR":
      return { type: "row", children };
    case "TH":
      return { type: "columnheader", children };
    case "TD":
      return { type: "cell", children };
    case "THead":
    case "TBody":
    case "TFoot":
      return { type: "rowgroup", children };
    case "Figure":
      return { type: "figure", alt: node.alt || "", children };
    default:
      return { type: "group", children };
  }
}

// ---------------------------------------------------------------- DOM

const ARIA_ROLE = {
  heading: "heading",
  list: "list",
  listitem: "listitem",
  table: "table",
  row: "row",
  rowgroup: "rowgroup",
  columnheader: "columnheader",
  cell: "cell",
  figure: "img",
};

function wrapper(type, extra = {}) {
  const el = document.createElement("div");
  el.className = "ptk-block";
  const role = ARIA_ROLE[type];
  if (role) el.setAttribute("role", role);
  if (type === "heading") el.setAttribute("aria-level", String(extra.level));
  if (type === "figure" && extra.alt) el.setAttribute("aria-label", extra.alt);
  return el;
}

function lineBreak() {
  const br = document.createElement("br");
  br.setAttribute("role", "presentation");
  return br;
}

function appendLines(parent, lines, textDivs, used) {
  lines.forEach((line, n) => {
    if (n > 0) parent.append(lineBreak());
    for (const index of line) {
      const span = textDivs[index];
      if (span && !used.has(span)) {
        parent.append(span);
        used.add(span);
      }
    }
  });
}

/**
 * Moves the text layer's spans into reading order, inside elements that say
 * what they are. Only the order and nesting change: the spans keep their
 * absolute positions, so the page looks exactly the same.
 */
export function applyReadingOrder(container, blocks, textDivs) {
  const used = new Set();
  const fragment = document.createDocumentFragment();
  for (const block of blocks) {
    const el = wrapper(block.type, block);
    if (block.type === "list") {
      for (const lines of block.items) {
        const item = wrapper("listitem");
        appendLines(item, lines, textDivs, used);
        el.append(item);
      }
    } else if (block.type === "table") {
      block.rows.forEach((cells, r) => {
        const row = wrapper("row");
        for (const indexes of cells) {
          const cell = wrapper(r === 0 ? "columnheader" : "cell");
          appendLines(cell, [indexes], textDivs, used);
          row.append(cell);
        }
        el.append(row);
      });
    } else {
      appendLines(el, block.lines, textDivs, used);
    }
    fragment.append(el);
  }
  // Anything left over (there shouldn't be) keeps its place at the end.
  const leftovers = textDivs.filter((span) => span.isConnected && !used.has(span));
  container.replaceChildren(fragment);
  if (leftovers.length) {
    const rest = wrapper("text");
    rest.append(...leftovers);
    container.append(rest);
  }
}

/**
 * The same for a tagged page: the marked content spans PDF.js made are moved
 * into the structure the PDF describes. Content the tree doesn't mention
 * (page furniture, usually) stays after it.
 */
export function applyTaggedOrder(container, tree) {
  const byId = new Map();
  container.querySelectorAll(".markedContent[id]").forEach((el) => byId.set(el.id, el));
  const fragment = document.createDocumentFragment();
  const build = (node, parent) => {
    if (node.type === "content") {
      const el = byId.get(node.id);
      if (el) {
        parent.append(el);
        byId.delete(node.id);
      }
      return;
    }
    const el = wrapper(node.type, node);
    node.children.forEach((child) => build(child, el));
    parent.append(el);
  };
  build(tree, fragment);
  const rest = Array.from(container.childNodes);
  container.replaceChildren(fragment, ...rest);
}
