// Text and ticks added to forms that have no fields.
//
// Each item is kept in PDF points, in the page's own coordinates before the
// page's /Rotate is applied, so zooming and rotated or landscape pages never
// move it. PDF.js's page viewport converts between those points and the
// pixels on screen.
//
// A text item's point is where its first letter sits on the baseline. A
// tick's point is the top-left corner of its box, as the page is shown.

export const TEXT_SIZE = 12;
export const TICK_SIZE = 14;

// How far down a line of text sits in its box on screen, as a share of the
// font size. The box is 1.2em high and the text is centred in it.
export const TEXT_BASELINE = 0.9;

// A tick in a 16 x 16 box with y going down, as an SVG path. The screen and
// the saved copy draw the same path.
export const TICK_PATH = "M3 8.5 L6.5 12 L13 4";
export const TICK_STROKE = 2;

// The page rotation PDF.js shows: a multiple of 90 from 0 to 270, else 0.
export function pageRotation(angle) {
  if (!Number.isInteger(angle) || angle % 90 !== 0) return 0;
  return ((angle % 360) + 360) % 360;
}

// Pixels from the page's top-left corner on screen, for a point in PDF points.
export function toScreen(viewport, { x, y }) {
  const [left, top] = viewport.convertToViewportPoint(x, y);
  return { left, top };
}

// The point in PDF points under a pixel on screen.
export function toPdf(viewport, left, top) {
  const [x, y] = viewport.convertToPdfPoint(left, top);
  return { x, y };
}

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

// The point moved by (dx, dy) pixels on screen, kept on the page.
export function moveOnScreen(viewport, point, dx, dy) {
  const { left, top } = toScreen(viewport, point);
  return toPdf(viewport, clamp(left + dx, 0, viewport.width), clamp(top + dy, 0, viewport.height));
}

// A new item for a click at (left, top) on screen: text starts there, and a
// tick is centred on it.
export function newItem(viewport, scale, page, type, left, top) {
  if (type === "tick") {
    const half = (TICK_SIZE * scale) / 2;
    return { page, type, size: TICK_SIZE, ...toPdf(viewport, left - half, top - half) };
  }
  return { page, type: "text", size: TEXT_SIZE, text: "", ...toPdf(viewport, left, top) };
}

export function isEmpty(item) {
  return item.type === "text" && item.text.trim() === "";
}
