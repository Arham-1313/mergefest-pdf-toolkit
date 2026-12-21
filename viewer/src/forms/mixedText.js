// Writes text that the standard PDF font can't write on its own, like Hindi
// and ₹, into the filled-in copy: in added text, and as form fields'
// appearances. Each run of the text is written in the font that has it:
// Helvetica for "Ravi ", and the shaped Noto font (hindi.js) for "रवि". This
// file and hindi.js are only loaded when a copy has such text.

import {
  beginText,
  defaultDropdownAppearanceProvider,
  defaultOptionListAppearanceProvider,
  defaultTextFieldAppearanceProvider,
  endText,
  PDFDropdown,
  PDFName,
  PDFOptionList,
  PDFTextField,
  popGraphicsState,
  pushGraphicsState,
  rgb,
  rotateAndSkewTextDegreesAndTranslate,
  setFillingColor,
  setFontAndSize,
  showText,
} from "pdf-lib";

import { splitRuns, standardFontCanWrite } from "./charset.js";
import { createShapedFont, subsetFont, turn } from "./hindi.js";

// The fonts' names in a field's appearance.
const SHAPED = PDFName.of("Shaped");

// Stands for a line of a field's text while pdf-lib lays the field out, and is
// swapped for the line's own drawing afterwards (see withLines).
class Line {
  constructor(text) {
    this.text = text;
  }
}

// pdf-lib's own appearances, which handle alignment, font size, several
// lines, combs, borders and colours.
const PROVIDERS = [
  [PDFTextField, defaultTextFieldAppearanceProvider],
  [PDFDropdown, defaultDropdownAppearanceProvider],
  [PDFOptionList, defaultOptionListAppearanceProvider],
];

// pdf-lib draws each line of a field as BT, colour, Tf, then Tm and Tj for
// each line, and ET. This swaps every such block that holds Lines for the
// colour and drawLine(text, { x, y, size }) for each line.
function withLines(operators, drawLine) {
  const out = [];
  for (let i = 0; i < operators.length; i++) {
    if (operators[i].name !== "BT") {
      out.push(operators[i]);
      continue;
    }
    let end = i + 1;
    while (end < operators.length && operators[end].name !== "ET") end += 1;
    const block = operators.slice(i + 1, end);
    if (!block.some((op) => op.name === "Tj" && op.args[0] instanceof Line)) {
      out.push(...operators.slice(i, end + 1));
    } else {
      let size = 0;
      let at = null;
      for (const op of block) {
        if (op.name === "Tf") size = op.args[1].asNumber();
        else if (op.name === "Tm") at = op.args.map((n) => n.asNumber());
        else if (op.name === "Tj")
          out.push(...drawLine(op.args[0].text, { x: at[4], y: at[5], size }));
        else out.push(op);
      }
    }
    i = end;
  }
  return out;
}

// helvetica: the standard font, as pdf-lib embedded it. shaper: from
// shaper.js. Call finish() once everything is written, before saving.
export function createTextWriter(doc, helvetica, shaper) {
  const { context } = doc;
  const shaped = createShapedFont(doc, shaper);
  const standardNames = new Map();

  function runWidth(run, size) {
    if (run.shaped) return shaped.width(run.text, size);
    // Tj doesn't kern, so neither does this, unlike widthOfTextAtSize().
    let total = 0;
    for (const ch of run.text) total += helvetica.widthOfTextAtSize(ch, size);
    return total;
  }

  function width(text, size) {
    return splitRuns(text).reduce((total, run) => total + runWidth(run, size), 0);
  }

  /** The characters of text that neither font has. */
  function missing(text) {
    return Array.from(text).filter((ch) => {
      const codePoint = ch.codePointAt(0);
      return !/\s/.test(ch) && !standardFontCanWrite(codePoint) && !shaper.nominalGlyph(codePoint);
    });
  }

  // One line of text with its baseline starting at (x, y), turned by rotate
  // degrees. Each run starts where the one before it ended.
  function lineOperators(text, { x, y, size, rotate = 0, names }) {
    const { cos, sin } = turn(rotate);
    const runs = splitRuns(text);
    const ops = [];
    let along = 0;
    runs.forEach((run, i) => {
      const start = { x: x + along * cos, y: y + along * sin };
      if (run.shaped) {
        ops.push(
          ...shaped.operators(run.text, {
            ...start,
            size,
            rotate,
            fontName: names.shaped,
            // Only the last run ends with a space: one in the middle would
            // push the next run along.
            endSpace: i === runs.length - 1,
          }),
        );
      } else {
        ops.push(
          beginText(),
          setFontAndSize(names.standard, size),
          rotateAndSkewTextDegreesAndTranslate(rotate, 0, 0, start.x, start.y),
          showText(helvetica.encodeText(run.text)),
          endText(),
        );
      }
      along += runWidth(run, size);
    });
    return ops;
  }

  // Draws added text on a page, in black, like page.drawText() does.
  function drawText(page, text, { x, y, size, rotate = 0 }) {
    if (!standardNames.has(page.ref)) {
      standardNames.set(page.ref, page.node.newFontDictionary(helvetica.name, helvetica.ref));
    }
    const names = { standard: standardNames.get(page.ref), shaped: shaped.fontNameOn(page) };
    page.pushOperators(
      pushGraphicsState(),
      setFillingColor(rgb(0, 0, 0)),
      ...lineOperators(text, { x, y, size, rotate, names }),
      popGraphicsState(),
    );
  }

  // Stands in for Helvetica while pdf-lib lays a field out: it measures text
  // in both fonts, and is as tall as the taller of the two, so Hindi's
  // matras fit in the box.
  const layoutFont = {
    name: helvetica.name,
    ref: helvetica.ref,
    encodeText: (text) => new Line(text),
    widthOfTextAtSize: width,
    heightAtSize(size, options = {}) {
      const { ascent, descent } = shaper.metrics;
      const shapedHeight =
        ((options.descender === false ? ascent : ascent - descent) / 1000) * size;
      return Math.max(helvetica.heightAtSize(size, options), shapedHeight);
    },
  };

  // Draws a text field, dropdown or list the way pdf-lib would, with its
  // text in both fonts. The field's value is already set; this is only what
  // readers show. Returns false for other kinds of field.
  function updateAppearance(form, field) {
    const provider = PROVIDERS.find(([type]) => field instanceof type)?.[1];
    if (!provider) return false;
    const names = { standard: PDFName.of(helvetica.name), shaped: SHAPED };
    for (const widget of field.acroField.getWidgets()) {
      const drawn = provider(field, widget, layoutFont);
      const operators = withLines(Array.isArray(drawn) ? drawn : drawn.normal, (text, at) =>
        lineOperators(text, { ...at, names }),
      );
      // As pdf-lib makes appearances, with both fonts in its resources.
      const { width: boxWidth, height: boxHeight } = widget.getRectangle();
      const appearance = context.formXObject(operators, {
        Resources: { Font: { [helvetica.name]: helvetica.ref, Shaped: shaped.ref } },
        BBox: context.obj([0, 0, boxWidth, boxHeight]),
        Matrix: context.obj([1, 0, 0, 1, 0, 0]),
      });
      widget.setNormalAppearance(context.register(appearance));
      widget.removeRolloverAppearance();
      widget.removeDownAppearance();
    }
    form.markFieldAsClean(field.ref);
    return true;
  }

  // Adds the shaped font, with only the glyphs used, to the document.
  function finish() {
    shaped.finish(subsetFont(shaper.fontBytes, shaped.glyphIds));
  }

  return { width, missing, drawText, updateAppearance, finish };
}
