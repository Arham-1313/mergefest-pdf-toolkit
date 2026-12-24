// The parts of a page that "Dim pages" leaves as they are: photos and logos
// keep their real colours, and highlight annotations stay highlighted. Each
// is a box in fractions of the page, { kind, left, top, width, height }.

// Images that together cover this much of the page are a scan: they're the
// page itself, so they're dimmed like any other page.
export const SCAN_COVERAGE = 0.75;
// Smaller images, like bullets and icons, are dimmed with the text around them.
const MIN_AREA = 0.0005;
// Each picture is a step in the page's filter, so there's a limit.
const MAX_PICTURES = 40;
// About half a pixel of a page on a phone.
const INSET = 0.001;

// Annotation flags that keep an annotation from being drawn.
const HIDDEN = 2;
const NO_VIEW = 32;

const clamp = (value) => Math.min(Math.max(value, 0), 1);

function box(kind, left, top, right, bottom) {
  const x0 = clamp(Math.min(left, right));
  const y0 = clamp(Math.min(top, bottom));
  return {
    kind,
    left: x0,
    top: y0,
    width: clamp(Math.max(left, right)) - x0,
    height: clamp(Math.max(top, bottom)) - y0,
  };
}

const area = (b) => b.width * b.height;

/**
 * PDF.js's `page.imageCoordinates` (from rendering with recordImages): for
 * each image, three corners of it in fractions of the canvas.
 */
export function imageBoxes(coordinates) {
  const boxes = [];
  if (!coordinates) return boxes;
  for (let i = 0; i + 5 < coordinates.length; i += 6) {
    const [x0, y0, x1, y1, x2, y2] = coordinates.subarray
      ? coordinates.subarray(i, i + 6)
      : coordinates.slice(i, i + 6);
    // The fourth corner of the parallelogram.
    const x3 = x1 + x2 - x0;
    const y3 = y1 + y2 - y0;
    const xs = [x0, x1, x2, x3];
    const ys = [y0, y1, y2, y3];
    boxes.push(box("image", Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)));
  }
  return boxes;
}

/** Highlight annotations, from `page.getAnnotations()`, with the page's viewport at scale 1. */
export function highlightBoxes(annotations, viewport) {
  const boxes = [];
  if (!annotations || !viewport?.convertToViewportPoint) return boxes;
  // A box in PDF points -> a box in fractions of the page, the right way up.
  const fraction = (x0, y0, x1, y1) => {
    const [left, top] = viewport.convertToViewportPoint(x0, y0);
    const [right, bottom] = viewport.convertToViewportPoint(x1, y1);
    return box(
      "highlight",
      left / viewport.width,
      top / viewport.height,
      right / viewport.width,
      bottom / viewport.height,
    );
  };
  for (const annotation of annotations) {
    if (annotation.subtype !== "Highlight") continue;
    if ((annotation.annotationFlags ?? 0) & (HIDDEN | NO_VIEW)) continue;
    const quads = annotation.quadPoints;
    if (quads && quads.length >= 8) {
      // One box per highlighted line.
      for (let i = 0; i + 7 < quads.length; i += 8) {
        const xs = [quads[i], quads[i + 2], quads[i + 4], quads[i + 6]];
        const ys = [quads[i + 1], quads[i + 3], quads[i + 5], quads[i + 7]];
        boxes.push(fraction(Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)));
      }
    } else if (annotation.rect) {
      boxes.push(fraction(...annotation.rect));
    }
  }
  return boxes;
}

/** The pictures to leave undimmed on a page. */
export function pagePictures({ imageCoordinates, annotations, viewport }) {
  const images = imageBoxes(imageCoordinates)
    .filter((b) => area(b) >= MIN_AREA)
    // A hair inside the image, so the paper round its edge stays dimmed.
    .map((b) => ({
      ...b,
      left: b.left + INSET,
      top: b.top + INSET,
      width: Math.max(0, b.width - 2 * INSET),
      height: Math.max(0, b.height - 2 * INSET),
    }));
  const coverage = images.reduce((total, b) => total + area(b), 0);
  const kept = coverage >= SCAN_COVERAGE ? [] : images;
  return kept
    .concat(highlightBoxes(annotations, viewport).filter((b) => area(b) > 0))
    .sort((a, b) => area(b) - area(a))
    .slice(0, MAX_PICTURES);
}
