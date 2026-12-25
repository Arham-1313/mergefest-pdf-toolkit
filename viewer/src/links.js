export function safeLinkUrl(url) {
  if (typeof url !== "string") return null;

  try {
    const parsed = new URL(url);

    if (["http:", "https:", "mailto:"].includes(parsed.protocol)) {
      return parsed.href;
    }
  } catch {
    return null;
  }

  return null;
}
export function linkPosition(rect, viewport) {
  const [a, b, c, d, e, f] = viewport.transform;

  function convert(x, y) {
    return [a * x + c * y + e, b * x + d * y + f];
  }

  const [x1, y1] = convert(rect[0], rect[1]);
  const [x2, y2] = convert(rect[2], rect[3]);

  return {
    left: Math.min(x1, x2),
    top: Math.min(y1, y2),
    width: Math.abs(x2 - x1),
    height: Math.abs(y2 - y1),
  };
}
export async function resolveDestination(pdf, destination) {
  const dest =
    typeof destination === "string" ? await pdf.getDestination(destination) : destination;

  if (!Array.isArray(dest) || dest.length < 2) {
    return null;
  }

  const pageIndex = typeof dest[0] === "number" ? dest[0] : await pdf.getPageIndex(dest[0]);

  if (!Number.isInteger(pageIndex) || pageIndex < 0 || pageIndex >= pdf.numPages) {
    return null;
  }

  return {
    pageNumber: pageIndex + 1,
    type: dest[1]?.name,
    args: dest.slice(2),
  };
}
