// How "Dim pages" changes colours: paper goes dark, black text goes light,
// and everything else keeps its hue. viewer.css applies this to the page
// canvas as an SVG filter built from these tables (see DimFilter.jsx), so the
// browser does the work and the drawn page itself is never changed.
//
// Each colour is moved along its own hue, towards black or white, so that
// its contrast against the page is about what it was against white paper:
// a zebra row stays a zebra row, and text stays as readable as it was.
// Faint fills get a little more contrast, colours that look like text
// (3.5:1 or more) are lifted to at least 4.5:1, and black text is toned down
// from 21:1 to the page's text colour, so the page isn't glaring.

// Paper becomes `background`, black becomes `foreground`.
export const DIM_PAGE_COLORS = Object.freeze({ foreground: "#e6e6e6", background: "#181818" });

const hexToRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);

export const toLinear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
export const toSrgb = (l) => (l <= 0.0031308 ? 12.92 * l : 1.055 * l ** (1 / 2.4) - 0.055);

/** WCAG relative luminance of sRGB values from 0 to 1. */
export const luminance = ([r, g, b]) =>
  0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);

const backgroundY = luminance(hexToRgb(DIM_PAGE_COLORS.background));
const foregroundY = luminance(hexToRgb(DIM_PAGE_COLORS.foreground));

// Contrast against white paper -> contrast against the dark page. Straight
// lines between these points, on a log scale. Faint fills get a little more
// contrast, as small differences are harder to see on a dark screen.
const CONTRAST_CURVE = [
  [1, 1],
  [1.25, 1.4],
  [2, 2.2],
  [3.5, 4.9],
  [7, 7.6],
  [21, (foregroundY + 0.05) / (backgroundY + 0.05)],
];

function dimContrast(contrast) {
  const x = Math.log(contrast);
  for (let i = 1; i < CONTRAST_CURVE.length; i += 1) {
    const [x0, y0] = CONTRAST_CURVE[i - 1].map(Math.log);
    const [x1, y1] = CONTRAST_CURVE[i].map(Math.log);
    if (x <= x1 || i === CONTRAST_CURVE.length - 1) {
      return Math.exp(y0 + ((Math.min(x, x1) - x0) * (y1 - y0)) / (x1 - x0));
    }
  }
  return contrast;
}

/** The luminance a colour of luminance `y` gets on the dim page. */
export function dimLuminance(y) {
  const onPaper = 1.05 / (y + 0.05);
  return Math.max(0, (backgroundY + 0.05) * dimContrast(onPaper) - 0.05);
}

// For a colour of luminance y (0 to 1), how to get from it to the dimmed
// colour: out = colour * scale + lift, in sRGB. Darker: scale down towards
// black. Lighter: mix with white, as far as needed.
function step(y) {
  const grey = toSrgb(y);
  const target = toSrgb(dimLuminance(y));
  if (target <= grey) return { scale: grey > 0 ? target / grey : 1, lift: 0 };
  const lift = grey < 1 ? (target - grey) / (1 - grey) : 0;
  return { scale: 1 - lift, lift };
}

const round = (value) => Math.round(value * 1e5) / 1e5;

/**
 * Lookup tables for the filter, each a list of values for inputs evenly
 * spaced from 0 to 1, as SVG's feComponentTransfer "table" wants them:
 * `linear` turns sRGB into linear light, `scale` and `lift` are indexed by
 * luminance.
 */
export function dimTables(size = 256) {
  const at = (i) => i / (size - 1);
  const steps = Array.from({ length: size }, (_, i) => step(at(i)));
  return {
    linear: Array.from({ length: size }, (_, i) => round(toLinear(at(i)))),
    scale: steps.map((s) => round(s.scale)),
    lift: steps.map((s) => round(s.lift)),
  };
}

// What feComponentTransfer's "table" does: straight lines between values.
function lookup(table, value) {
  const position = Math.min(Math.max(value, 0), 1) * (table.length - 1);
  const i = Math.min(Math.floor(position), table.length - 2);
  return table[i] + (position - i) * (table[i + 1] - table[i]);
}

let tables;

/**
 * The dimmed colour of an [r, g, b] colour (0 to 255), worked out the same
 * way as the filter. For tests, and to check the filter in a browser.
 */
export function dimColor(rgb) {
  if (!tables) tables = dimTables();
  const srgb = rgb.map((c) => c / 255);
  const [r, g, b] = srgb.map((c) => lookup(tables.linear, c));
  const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  const scale = lookup(tables.scale, y);
  const lift = lookup(tables.lift, y);
  return srgb.map((c) => Math.round(Math.min(1, c * scale + lift) * 255));
}
