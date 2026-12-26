export const PAGE_GAP = 12;
export const ZOOM_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
export const MIN_ZOOM = ZOOM_STEPS[0];
export const MAX_ZOOM = ZOOM_STEPS[ZOOM_STEPS.length - 1];
// Safely below iOS Safari's 16.7M-pixel and 4096px single-dimension limits,
// leaving headroom for multiple nearby canvases in a 4GB mobile tab.
export const MAX_CANVAS_PIXELS = 4_000_000;
export const MAX_CANVAS_DIMENSION = 4096;

export function clampZoom(value) {
  return Math.min(Math.max(value, MIN_ZOOM), MAX_ZOOM);
}

export function normalizeInitialZoom(value) {
  if (typeof value === "number" && Number.isFinite(value) && value > 0) {
    return clampZoom(value);
  }
  return "fit-width";
}

// Where each page sits in the scrolling column. Sizes are in PDF points, i.e.
// at scale 1. Must match the CSS: PAGE_GAP above the first page and below
// every page.
export function layoutPages(sizes, scale, gap = PAGE_GAP) {
  let top = gap;
  return sizes.map((size) => {
    const box = {
      top,
      width: Math.floor(size.width * scale),
      height: Math.floor(size.height * scale),
    };
    top += box.height + gap;
    return box;
  });
}

// The page being read: the last one whose top edge has passed a line a third
// of the way down the view. At the very top that's always page 1, and at the
// very bottom the last page, even if it's too short to reach the line.
export function currentPage(layout, scrollTop, viewHeight) {
  if (layout.length === 0 || scrollTop <= 0) return 1;

  const last = layout[layout.length - 1];
  if (scrollTop + viewHeight >= last.top + last.height) return layout.length;

  const line = scrollTop + viewHeight / 3;
  let low = 0;
  let high = layout.length - 1;
  let page = 1;

  while (low <= high) {
    const mid = (low + high) >> 1;
    if (layout[mid].top <= line) {
      page = mid + 1;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }

  return page;
}

// Pages on screen, plus a screen's worth above and below, so they're drawn
// before the reader scrolls to them.
export function pagesNear(layout, scrollTop, viewHeight) {
  if (layout.length === 0) return [];

  const from = scrollTop - viewHeight;
  const to = scrollTop + 2 * viewHeight;

  let low = 0;
  let high = layout.length - 1;
  let first = layout.length;

  while (low <= high) {
    const mid = (low + high) >> 1;
    const box = layout[mid];
    if (box.top + box.height > from) {
      first = mid;
      high = mid - 1;
    } else {
      low = mid + 1;
    }
  }

  const pages = [];
  for (let i = first; i < layout.length; i += 1) {
    if (layout[i].top >= to) break;
    pages.push(i + 1);
  }
  return pages;
}

export function zoomIn(scale) {
  const next = ZOOM_STEPS.find((step) => step > scale + 0.01);
  return next === undefined ? scale : next;
}

export function zoomOut(scale) {
  const smaller = ZOOM_STEPS.filter((step) => step < scale - 0.01);
  return smaller.length ? smaller[smaller.length - 1] : scale;
}

export function clampScale(scale) {
  return Math.min(Math.max(scale, MIN_ZOOM), MAX_ZOOM);
}

export function fitWidth(pageWidth, viewWidth, gap = PAGE_GAP) {
  const scale = (viewWidth - 2 * gap) / pageWidth;
  return clampScale(scale);
}

// Distance and midpoint between two touch points.
export function pinchMetrics(p1, p2) {
  return {
    distance: Math.hypot(p2.x - p1.x, p2.y - p1.y),
    center: {
      x: (p1.x + p2.x) / 2,
      y: (p1.y + p2.y) / 2,
    },
  };
}

// Clamped zoom scale after pinching from startDistance to currentDistance.
export function pinchScale(startScale, startDistance, currentDistance) {
  if (startDistance <= 0 || currentDistance <= 0) return clampScale(startScale);
  return clampScale(startScale * (currentDistance / startDistance));
}

// Smooth scale step for trackpad pinch or Ctrl+wheel events.
export function wheelZoomScale(currentScale, deltaY) {
  const clampedDelta = Math.min(Math.max(deltaY, -240), 240);
  return clampScale(currentScale * Math.exp(-clampedDelta * 0.002));
}

// Fits the entire page inside the viewport, for both portrait and landscape pages.
export function fitPage(pageWidth, pageHeight, viewWidth, viewHeight, gap = PAGE_GAP) {
  const widthScale = (viewWidth - 2 * gap) / pageWidth;
  const heightScale = (viewHeight - 2 * gap) / pageHeight;
  const scale = Math.min(widthScale, heightScale);

  return Math.min(Math.max(scale, ZOOM_STEPS[0]), ZOOM_STEPS[ZOOM_STEPS.length - 1]);
}

// Device pixel ratio capped so total pixels <= maxPixels and max side <= maxDimension.
export function cappedPixelRatio(
  width,
  height,
  devicePixelRatio = 1,
  maxPixels = MAX_CANVAS_PIXELS,
  maxDimension = MAX_CANVAS_DIMENSION,
) {
  if (width <= 0 || height <= 0 || devicePixelRatio <= 0) return devicePixelRatio;
  const areaRatio = Math.sqrt(maxPixels / (width * height));
  const dimRatio = maxDimension / Math.max(width, height);
  return Math.min(devicePixelRatio, areaRatio, dimRatio);
}

// The portion of a page (in page-local CSS pixels) currently inside viewportRect,
// or null if the page is completely outside the viewport.
export function visiblePageRect(pageRect, viewportRect) {
  const rawLeft = Math.max(0, viewportRect.left - pageRect.left);
  const rawTop = Math.max(0, viewportRect.top - pageRect.top);
  const rawRight = Math.min(pageRect.width, viewportRect.left + viewportRect.width - pageRect.left);
  const rawBottom = Math.min(
    pageRect.height,
    viewportRect.top + viewportRect.height - pageRect.top,
  );

  if (rawRight <= rawLeft || rawBottom <= rawTop) return null;

  const left = Math.floor(rawLeft);
  const top = Math.floor(rawTop);
  const width = Math.min(pageRect.width - left, Math.ceil(rawRight) - left);
  const height = Math.min(pageRect.height - top, Math.ceil(rawBottom) - top);
  if (width <= 0 || height <= 0) return null;

  return { left, top, width, height };
}

// A fit-width scale can lie between two presets. Stop there on the way
// back, so the reverse button sequence can return to the original scale.
export function zoomStep(scale, next, fit) {
  return (scale < fit && fit < next) || (next < fit && fit < scale) ? fit : next;
}

function clamp(value, maximum) {
  return Math.max(0, Math.min(value, maximum));
}

// The page an app asked for, as a whole number. Apps pass what they read from
// a URL: 2.5 is rounded, "3" is 3, and NaN, Infinity or "abc" mean page 1.
export function wholePage(value) {
  const number = typeof value === "string" && value.trim() ? Number(value) : value;
  return Number.isFinite(number) ? Math.round(number) : 1;
}

function bottom(box) {
  return box ? box.top + box.height : 0;
}

// .ptk-pages has width: max-content and min-width: 100%.
export function contentSize(layout, viewWidth, gap = PAGE_GAP) {
  const last = layout[layout.length - 1];
  return {
    width: layout.reduce((width, box) => Math.max(width, box.width), viewWidth),
    height: last ? bottom(last) + gap : 0,
  };
}

// Page heights scale, but the space after a page is a fixed pixel offset.
// index -1 denotes the space before page 1.
export function captureAnchor(layout, viewport, gap = PAGE_GAP) {
  if (!layout.length) return null;
  const { width, height, scrollTop = 0, scrollLeft = 0, focusX, focusY } = viewport;
  const size = contentSize(layout, width, gap);
  const viewX = focusX !== undefined && width > 0 ? focusX / width : 0.5;
  // A short document can still have text at the centre. Fall back to the
  // top only when the centre is in blank space below the entire document.
  const viewY =
    focusY !== undefined && height > 0 ? focusY / height : height / 2 > size.height ? 0 : 0.5;
  const y = clamp(scrollTop + height * viewY, size.height);
  let index = layout.length - 1;
  while (index >= 0 && layout[index].top > y) index -= 1;

  const box = layout[index];
  const inPage = index >= 0 && y < bottom(box);
  const reference = box || layout[0];
  // margin: 0 auto centres every page in the same scrollable column.
  const x = scrollLeft + width * viewX - size.width / 2;
  return {
    index,
    inPage,
    fraction: inPage ? (y - box.top) / box.height : 0,
    offset: inPage ? 0 : y - bottom(box),
    centerOffset: reference.width ? x / reference.width : 0,
    viewX,
    viewY,
  };
}

export function restoreAnchor(layout, anchor, viewport, gap = PAGE_GAP) {
  if (!layout.length || !anchor) return { scrollTop: 0, scrollLeft: 0 };
  const { width, height } = viewport;
  const size = contentSize(layout, width, gap);
  const box = layout[Math.min(anchor.index, layout.length - 1)];
  const reference = box || layout[0];
  const y = anchor.inPage
    ? reference.top + anchor.fraction * reference.height
    : bottom(box) + anchor.offset;
  const x = size.width / 2 + anchor.centerOffset * reference.width;
  return {
    scrollTop: clamp(y - anchor.viewY * height, size.height - height),
    scrollLeft: clamp(x - (anchor.viewX ?? 0.5) * width, size.width - width),
  };
}
