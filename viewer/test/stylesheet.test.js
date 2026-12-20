import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cwd } from "node:process";

import { describe, expect, it } from "vitest";

// The stylesheet is imported into other apps' pages (Omniport's), so it must
// only style the viewer's own elements. These read the CSS as text: jsdom
// doesn't apply stylesheets well enough to check it there.
const read = (path) => readFileSync(resolve(cwd(), path), "utf8").replace(/\r\n/g, "\n");
const SOURCES = ["src/viewer.css", "src/textLayer.css"];

// Every selector in a stylesheet, with the at-rules it's inside left out.
// Keyframe steps (from, to, 50%) aren't selectors, so they're skipped.
function selectors(css) {
  const found = [];
  const stack = [];
  let prelude = "";
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const char of text) {
    if (char === "{") {
      const head = prelude.trim();
      const inKeyframes = stack.some((open) => open.startsWith("@keyframes"));
      if (!head.startsWith("@") && !inKeyframes) {
        found.push(...head.split(/,(?![^()]*\))/).map((selector) => selector.trim()));
      }
      stack.push(head);
      prelude = "";
    } else if (char === "}") {
      stack.pop();
      prelude = "";
    } else if (char === ";") {
      prelude = "";
    } else {
      prelude += char;
    }
  }
  return found;
}

describe("the viewer's stylesheet", () => {
  it("finds the selectors of a stylesheet", () => {
    const css = `
      /* a { comment } */
      @import "./other.css";
      .a, .b:is(span, br) > .c { color: red; }
      @media (min-width: 1px) { .d { color: blue; } }
      @keyframes spin { from { opacity: 0; } 50% { opacity: 1; } }
      :root { --x: 1; }
    `;
    expect(selectors(css)).toEqual([".a", ".b:is(span, br) > .c", ".d", ":root"]);
  });

  it.each(SOURCES)("only styles the viewer's own elements: %s", (path) => {
    const all = selectors(read(path));
    expect(all.length).toBeGreaterThan(5);
    // Either one of our classes, or PDF.js's text layer inside one of our pages.
    const outside = all.filter(
      (selector) =>
        !/^\.ptk-/.test(selector) && !selector.startsWith(":where(.ptk-page) .textLayer"),
    );
    expect(outside).toEqual([]);
  });

  it("doesn't ship PDF.js's own viewer stylesheet", () => {
    for (const path of SOURCES) {
      const imports = read(path).match(/@import[^;]+;/g) ?? [];
      expect(imports.filter((line) => !line.includes('"./'))).toEqual([]);
    }
    expect(read("src/viewer.css")).toContain('@import "./textLayer.css";');
  });

  it("has the text layer rules of the PDF.js version in use", () => {
    // src/textLayer.css is a copy of the text layer rules in PDF.js's
    // stylesheet. If this fails after upgrading pdfjs-dist, PDF.js changed
    // them: compare its `.textLayer` blocks with src/textLayer.css, copy over
    // what the viewer uses, then put the new hash here.
    const pdfjs = read("node_modules/pdfjs-dist/web/pdf_viewer.css");
    const blocks = [];
    let from = 0;
    for (;;) {
      const start = pdfjs.indexOf("\n.textLayer {\n", from);
      if (start === -1) break;
      let depth = 0;
      let end = start;
      for (let i = start; i < pdfjs.length; i += 1) {
        if (pdfjs[i] === "{") depth += 1;
        if (pdfjs[i] === "}") {
          depth -= 1;
          if (depth === 0) {
            end = i + 1;
            break;
          }
        }
      }
      blocks.push(pdfjs.slice(start + 1, end));
      from = end;
    }
    expect(blocks).toHaveLength(3);
    const hash = createHash("sha256").update(blocks.join("\n")).digest("hex");
    expect(hash).toBe("6f55a98efbefeb18dc358b604ed6f70e519fcb3de05d9009da464de6d0e60354");
  });
});
