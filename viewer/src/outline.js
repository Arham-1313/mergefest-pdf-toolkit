import { safeLinkUrl } from "./links.js";

// Nobody reads chapters nested this deep, and a hostile PDF could nest
// thousands of levels, so deeper entries are left out.
const MAX_DEPTH = 12;
// Every entry that is shown costs a few nodes. This keeps an outline of a
// million entries from filling the page with them.
const MAX_ENTRIES = 5000;
const MAX_TITLE = 300;

function cleanTitle(title) {
  if (typeof title !== "string") return "Untitled";
  // Control characters (a NUL is common in badly made PDFs) become spaces.
  const text = Array.from(title, (ch) => {
    const code = ch.charCodeAt(0);
    return code < 32 || code === 127 ? " " : ch;
  })
    .join("")
    .replace(/\s+/g, " ")
    .trim();
  if (!text) return "Untitled";
  return text.length > MAX_TITLE ? `${text.slice(0, MAX_TITLE - 1)}…` : text;
}

// A destination is a name or an array whose first item says which page.
// Whether it points to a real page is found out when it is followed, so one
// that's broken is still listed and doesn't stop the others.
function cleanDestination(dest) {
  if (typeof dest === "string") return dest.length > 0 ? dest : null;
  return Array.isArray(dest) && dest.length >= 2 ? dest : null;
}

// What PDF.js's getOutline() gives, as the entries the contents show:
// { id, title, dest, url, open, items }. Only a destination inside the PDF, or a
// website the viewer's link rule allows (see safeLinkUrl), makes an entry
// something to choose; any other entry is shown as plain text. Null when there
// is nothing to show.
export function normaliseOutline(raw) {
  let budget = MAX_ENTRIES;

  function entries(list, depth, prefix) {
    if (!Array.isArray(list) || depth > MAX_DEPTH) return [];
    const result = [];
    for (const entry of list) {
      if (budget <= 0) break;
      if (!entry || typeof entry !== "object") continue;
      budget -= 1;
      const id = `${prefix}${result.length + 1}`;
      const dest = cleanDestination(entry.dest);
      result.push({
        id,
        title: cleanTitle(entry.title),
        dest,
        url: dest ? null : safeLinkUrl(entry.url ?? entry.unsafeUrl),
        // A positive count is how a PDF says its entry starts open.
        open: Number(entry.count) > 0,
        items: entries(entry.items, depth + 1, `${id}-`),
      });
    }
    return result;
  }

  const items = entries(raw, 1, "");
  return items.length > 0 ? items : null;
}

// The ids of the entries that start open, which have entries to show.
export function openByDefault(items) {
  const ids = [];
  const stack = [...items];
  while (stack.length > 0) {
    const entry = stack.pop();
    if (entry.open && entry.items.length > 0) ids.push(entry.id);
    stack.push(...entry.items);
  }
  return ids;
}
