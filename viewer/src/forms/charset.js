// Which text the standard PDF font can write, and which needs the shaped font
// (Noto, through hindi.js). Helvetica, like every standard PDF font in
// pdf-lib, writes the WinAnsi characters: Latin-1 and a few more. Anything
// else, like Hindi or ₹, has to be shaped.

const WIN_ANSI_EXTRA = new Set(
  Array.from("€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ", (ch) => ch.codePointAt(0)),
);

export function standardFontCanWrite(codePoint) {
  return (
    (codePoint >= 0x20 && codePoint <= 0x7e) ||
    (codePoint >= 0xa0 && codePoint <= 0xff) ||
    WIN_ANSI_EXTRA.has(codePoint)
  );
}

// Line breaks and tabs are laid out by the field, not written as characters.
const LAYOUT = /[\r\n\t]/;

/** Whether any of the text needs the shaped font. */
export function needsShaping(text) {
  if (typeof text !== "string") return false;
  for (const ch of text) {
    if (!LAYOUT.test(ch) && !standardFontCanWrite(ch.codePointAt(0))) return true;
  }
  return false;
}

// Spaces both fonts have. They go with the text before them, so a word and
// the space after it are written together.
const NEUTRAL = /[ \u00a0]/;

/**
 * Splits text into runs for one font each: [{ text, shaped }]. "Ravi रवि"
 * gives "Ravi " in Helvetica and "रवि" shaped.
 */
export function splitRuns(text) {
  const runs = [];
  let pending = "";
  for (const ch of text) {
    const last = runs[runs.length - 1];
    if (NEUTRAL.test(ch)) {
      if (last) last.text += ch;
      else pending += ch;
      continue;
    }
    const shaped = !standardFontCanWrite(ch.codePointAt(0));
    if (last && last.shaped === shaped) last.text += ch;
    else runs.push({ text: pending + ch, shaped });
    pending = "";
  }
  if (pending) runs.push({ text: pending, shaped: false });
  return runs;
}
