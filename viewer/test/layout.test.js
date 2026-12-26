import { describe, expect, it } from "vitest";

import {
  MAX_CANVAS_DIMENSION,
  MAX_CANVAS_PIXELS,
  PAGE_GAP,
  cappedPixelRatio,
  captureAnchor,
  clampScale,
  contentSize,
  currentPage,
  fitPage,
  fitWidth,
  layoutPages,
  pagesNear,
  pinchMetrics,
  pinchScale,
  restoreAnchor,
  visiblePageRect,
  wheelZoomScale,
  zoomIn,
  zoomOut,
  zoomStep,
  wholePage,
} from "../src/layout.js";

const A4 = { width: 595, height: 842 };
const LANDSCAPE = { width: 842, height: 595 };
const GAP = 10;

describe("layoutPages", () => {
  it("stacks pages with a gap above, between and below", () => {
    expect(layoutPages([A4, A4], 1, 10)).toEqual([
      { top: 10, width: 595, height: 842 },
      { top: 862, width: 595, height: 842 },
    ]);
  });

  it("scales and rounds down", () => {
    const [page] = layoutPages([A4], 1.5);
    expect(page.width).toBe(892);
    expect(page.height).toBe(1263);
  });

  it("handles pages of different sizes", () => {
    const layout = layoutPages([A4, LANDSCAPE, A4], 1, 10);
    expect(layout.map((box) => box.top)).toEqual([10, 862, 1467]);
  });
});

describe("currentPage", () => {
  const layout = layoutPages([A4, A4, A4], 1, 10);

  it("is the first page at the top", () => {
    expect(currentPage(layout, 0, 600)).toBe(1);
  });

  it("changes once a page passes a third of the way down", () => {
    expect(currentPage(layout, 600, 600)).toBe(1);
    expect(currentPage(layout, 700, 600)).toBe(2);
  });

  it("handles exact boundary when page top equals the reading line", () => {
    const scrollTop = layout[1].top - 200;
    expect(currentPage(layout, scrollTop, 600)).toBe(2);
    expect(currentPage(layout, scrollTop - 1, 600)).toBe(1);
  });

  it("is the last page when scrolled to the bottom", () => {
    const bottom = layout[2].top + layout[2].height + 10 - 600;
    expect(currentPage(layout, bottom, 600)).toBe(3);
  });

  it("is the first page when everything fits on screen", () => {
    expect(currentPage(layoutPages([A4, A4], 0.5), 0, 2000)).toBe(1);
  });

  it("is 1 for an empty layout", () => {
    expect(currentPage([], 0, 600)).toBe(1);
  });

  it("finds pages accurately in large mixed-size documents", () => {
    const sizes = Array.from({ length: 300 }, (_, i) =>
      i % 3 === 0 ? { width: 842, height: 595 } : A4,
    );
    const largeLayout = layoutPages(sizes, 1, 12);
    const targetBox = largeLayout[249];
    expect(currentPage(largeLayout, targetBox.top, 800)).toBe(250);
  });
});

describe("initialPage and page navigation", () => {
  // The viewer scrolls to `top - PAGE_GAP` for initialPage, Previous and Next.
  const layout = layoutPages(Array(20).fill(A4), 1);

  it("reports page n after scrolling to the start of page n", () => {
    for (let n = 1; n <= 15; n += 1) {
      const scrollTop = layout[n - 1].top - PAGE_GAP;
      expect(currentPage(layout, scrollTop, 800)).toBe(n);
    }
  });

  it("the viewer's page-start offset is never negative", () => {
    expect(layout[0].top - PAGE_GAP).toBe(0);
  });
});

describe("pagesNear", () => {
  const layout = layoutPages(Array(10).fill(A4), 1, 10);

  it("includes a screen above and below", () => {
    expect(pagesNear(layout, 0, 600)).toEqual([1, 2]);
    expect(pagesNear(layout, 4000, 600)).toEqual([4, 5, 6, 7]);
  });

  it("excludes pages whose bottom equals the from boundary and top equals the to boundary", () => {
    const single = [{ top: 100, width: 500, height: 200 }];
    expect(pagesNear(single, 900, 600)).toEqual([]);
    expect(pagesNear(single, -1100, 600)).toEqual([]);
  });

  it("handles large documents with varying page heights", () => {
    const sizes = Array.from({ length: 300 }, (_, i) =>
      i % 2 === 0 ? { width: 595, height: 400 } : { width: 595, height: 1200 },
    );
    const largeLayout = layoutPages(sizes, 1, 10);
    const targetScroll = largeLayout[150].top;
    const nearby = pagesNear(largeLayout, targetScroll, 800);
    expect(nearby).toContain(151);
    expect(nearby[0]).toBeLessThan(151);
    expect(nearby[nearby.length - 1]).toBeGreaterThan(151);
  });

  it("is empty for an empty layout", () => {
    expect(pagesNear([], 0, 600)).toEqual([]);
  });

  it("follows a restored position after zoom", () => {
    const zoomed = layoutPages(Array(10).fill(A4), 2, 10);
    const view = { width: 800, height: 600 };
    const anchor = captureAnchor(layout, { scrollTop: 4000, scrollLeft: 0, ...view }, GAP);
    const { scrollTop } = restoreAnchor(zoomed, anchor, view, GAP);
    const pages = pagesNear(zoomed, scrollTop, view.height);
    const centre = scrollTop + view.height / 2;
    const centrePage = zoomed.findIndex((b) => b.top <= centre && centre < b.top + b.height) + 1;
    expect(pages).toContain(centrePage);
  });
});

describe("zoom", () => {
  it("steps up and down", () => {
    expect(zoomIn(1)).toBe(1.25);
    expect(zoomOut(1)).toBe(0.75);
  });

  it("snaps an in-between scale to the next step", () => {
    expect(zoomIn(1.1)).toBe(1.25);
    expect(zoomOut(1.1)).toBe(1);
  });

  it("stops at the ends", () => {
    expect(zoomIn(4)).toBe(4);
    expect(zoomOut(0.5)).toBe(0.5);
  });

  it("fits the width, within the zoom limits", () => {
    expect(fitWidth(595, 619, 12)).toBe(1);
    expect(fitWidth(595, 100)).toBe(0.5);
    expect(fitWidth(100, 5000)).toBe(4);
  });

  it("fits a portrait page within the viewport", () => {
    const scale = fitPage(595, 842, 800, 900);
    expect(scale).toBeCloseTo(876 / 842);
    expect(595 * scale).toBeLessThanOrEqual(800);
    expect(842 * scale).toBeLessThanOrEqual(900);
  });

  it("fits a landscape page within the viewport", () => {
    const scale = fitPage(842, 595, 800, 900);
    expect(scale).toBeCloseTo(776 / 842);
    expect(842 * scale).toBeLessThanOrEqual(800);
    expect(595 * scale).toBeLessThanOrEqual(900);
  });

  it("respects the minimum and maximum zoom limits", () => {
    expect(fitPage(595, 842, 100, 100)).toBe(0.5);
    expect(fitPage(100, 100, 5000, 5000)).toBe(4);
  });
});

describe("contentSize", () => {
  it("is as wide as the view or the widest page, and ends with a gap", () => {
    const layout = layoutPages([A4, LANDSCAPE], 1, 10);
    expect(contentSize(layout, 400, 10)).toEqual({ width: 842, height: 10 + 842 + 10 + 595 + 10 });
    expect(contentSize(layout, 1000, 10).width).toBe(1000);
  });

  it("is empty for an empty layout", () => {
    expect(contentSize([], 400, 10)).toEqual({ width: 400, height: 0 });
  });
});

// Move a reading position from one layout/view to another.
function move(fromLayout, toLayout, position, fromView, toView = fromView) {
  const anchor = captureAnchor(fromLayout, { ...position, ...fromView }, GAP);
  return restoreAnchor(toLayout, anchor, toView, GAP);
}

describe("captureAnchor", () => {
  const layout = layoutPages([A4, A4], 1, GAP); // tops 10 and 862
  const view = { width: 400, height: 600 };

  it("captures a position inside a page", () => {
    const anchor = captureAnchor(layout, { scrollTop: 400, scrollLeft: 0, ...view }, GAP);
    expect(anchor.index).toBe(0);
    expect(anchor.inPage).toBe(true);
    expect(anchor.fraction).toBeCloseTo((700 - 10) / 842, 10);
    expect(anchor.viewY).toBe(0.5);
  });

  it("captures a position inside a gap in pixels below the page above", () => {
    // centre at y = 857: page 1 ends at 852, page 2 starts at 862
    const anchor = captureAnchor(layout, { scrollTop: 557, scrollLeft: 0, ...view }, GAP);
    expect(anchor.inPage).toBe(false);
    expect(anchor.index).toBe(0);
    expect(anchor.offset).toBe(5);
  });

  it("captures the gap above the first page", () => {
    const anchor = captureAnchor(layout, { scrollTop: -296, scrollLeft: 0, ...view }, GAP);
    expect(anchor.index).toBe(-1);
    expect(anchor.offset).toBe(4);
  });

  it("captures the gap below the last page (overscroll is clamped to the end)", () => {
    const anchor = captureAnchor(layout, { scrollTop: 5000, scrollLeft: 0, ...view }, GAP);
    expect(anchor.index).toBe(1);
    expect(anchor.inPage).toBe(false);
    expect(anchor.offset).toBe(GAP);
  });

  it("treats the top edge of a page as inside it and the bottom edge as the gap", () => {
    const top = captureAnchor(layout, { scrollTop: 862 - 300, scrollLeft: 0, ...view }, GAP);
    expect(top.index).toBe(1);
    expect(top.inPage).toBe(true);
    expect(top.fraction).toBe(0);
    const bottom = captureAnchor(layout, { scrollTop: 852 - 300, scrollLeft: 0, ...view }, GAP);
    expect(bottom.index).toBe(0);
    expect(bottom.inPage).toBe(false);
    expect(bottom.offset).toBe(0);
  });

  it("returns null for an empty layout", () => {
    expect(captureAnchor([], { scrollTop: 0, scrollLeft: 0, ...view }, GAP)).toBeNull();
  });
});

describe("restoreAnchor", () => {
  const view = { width: 400, height: 600 };

  it("returns the top-left for an empty layout or no anchor", () => {
    expect(restoreAnchor([], null, view, GAP)).toEqual({ scrollTop: 0, scrollLeft: 0 });
    const anchor = captureAnchor(
      layoutPages([A4], 1, GAP),
      { scrollTop: 0, scrollLeft: 0, ...view },
      GAP,
    );
    expect(restoreAnchor([], anchor, view, GAP)).toEqual({ scrollTop: 0, scrollLeft: 0 });
  });

  it("restores a vertical position after zoom, not scrollTop times the ratio", () => {
    const one = layoutPages([A4, A4], 1, GAP);
    const two = layoutPages([A4, A4], 2, GAP);
    const result = move(one, two, { scrollTop: 400, scrollLeft: 0 }, view);
    // y = 10 + 690/842 * 1684 = 1390, centred in a 600px view
    expect(result.scrollTop).toBeCloseTo(1090, 6);
    expect(result.scrollTop).not.toBeCloseTo(800, 0);
  });

  it("restores a horizontal position after zoom", () => {
    const one = layoutPages([A4], 1, GAP); // 595 wide, view 400 -> scrollable
    const two = layoutPages([A4], 2, GAP); // 1190 wide
    // centre x = 100 + 200 = 300 -> 2.5px right of the page centre (297.5)
    const result = move(one, two, { scrollTop: 0, scrollLeft: 100 }, view);
    // new centre = 595 + (2.5 / 595) * 1190 = 600 -> scrollLeft 400
    expect(result.scrollLeft).toBeCloseTo(400, 6);
  });

  it("keeps a position inside a page gap exact, because gaps do not scale", () => {
    const one = layoutPages([A4, A4], 1, GAP);
    const two = layoutPages([A4, A4], 2, GAP);
    // centre y = 857, 5px below page 1 (bottom at 852)
    const result = move(one, two, { scrollTop: 557, scrollLeft: 0 }, view);
    // page 1 now ends at 10 + 1684 = 1694 -> centre y = 1699
    expect(result.scrollTop).toBe(1699 - 300);
  });

  it("keeps the gap above the first page", () => {
    const one = layoutPages([A4, A4], 1, GAP);
    const two = layoutPages([A4, A4], 2, GAP);
    const anchor = captureAnchor(one, { scrollTop: -296, scrollLeft: 0, ...view }, GAP);
    expect(anchor.offset).toBe(4);
    const result = restoreAnchor(two, anchor, view, GAP);
    expect(result.scrollTop).toBe(0); // 4 - 300 clamped to the top
  });

  it("clamps to the scrollable range", () => {
    const one = layoutPages([A4, A4], 1, GAP);
    const two = layoutPages([A4, A4], 2, GAP);
    const bottom = contentSize(one, 400, GAP).height - 600;
    const result = move(one, two, { scrollTop: bottom, scrollLeft: 0 }, view);
    const max = contentSize(two, 400, GAP).height - 600;
    expect(result.scrollTop).toBeLessThanOrEqual(max);
    expect(result.scrollTop).toBeGreaterThanOrEqual(0);
  });
});

describe("pages of different sizes", () => {
  const sizes = [A4, LANDSCAPE, { width: 300, height: 400 }, A4, LANDSCAPE];
  const view = { width: 500, height: 600 };

  it("keeps the same part of the same page", () => {
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 1.5, GAP);
    // the centre of the landscape page's lower half
    const start = { scrollTop: one[1].top + 400 - 300, scrollLeft: 120 };
    const before = captureAnchor(one, { ...start, ...view }, GAP);
    const after = move(one, two, start, view);
    const again = captureAnchor(two, { ...after, ...view }, GAP);
    expect(again.index).toBe(before.index);
    expect(again.index).toBe(1);
    expect(again.fraction).toBeCloseTo(before.fraction, 2);
    expect(again.centerOffset).toBeCloseTo(before.centerOffset, 2);
  });

  it("round-trips from every page of a mixed document", () => {
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 2, GAP);
    one.forEach((box) => {
      const start = { scrollTop: box.top + box.height / 2 - 300, scrollLeft: 60 };
      const there = move(one, two, start, view);
      const back = move(two, one, there, view);
      expect(Math.abs(back.scrollTop - Math.max(0, start.scrollTop))).toBeLessThan(3);
    });
  });

  it("handles pages narrower than the view", () => {
    const narrow = layoutPages([{ width: 300, height: 400 }, A4], 1, GAP);
    const wide = layoutPages([{ width: 300, height: 400 }, A4], 2, GAP);
    const result = move(narrow, wide, { scrollTop: 100, scrollLeft: 0 }, view);
    expect(result.scrollLeft).toBeGreaterThanOrEqual(0);
    expect(Number.isFinite(result.scrollTop)).toBe(true);
  });
});

describe("zooming in five steps and back out", () => {
  const sizes = Array.from({ length: 241 }, (_, i) => (i % 3 === 1 ? LANDSCAPE : A4));
  const view = { width: 500, height: 700 };
  const steps = [1, 1.25, 1.5, 2, 3, 4];

  function roundTrip(start) {
    let position = start;
    for (let i = 0; i < 5; i += 1) {
      position = move(
        layoutPages(sizes, steps[i], GAP),
        layoutPages(sizes, steps[i + 1], GAP),
        position,
        view,
      );
    }
    for (let i = 5; i > 0; i -= 1) {
      position = move(
        layoutPages(sizes, steps[i], GAP),
        layoutPages(sizes, steps[i - 1], GAP),
        position,
        view,
      );
    }
    return position;
  }

  it("returns to the original position within a few pixels", () => {
    [900, 5000, 12345, 20000].forEach((scrollTop) => {
      const back = roundTrip({ scrollTop, scrollLeft: 40 });
      expect(Math.abs(back.scrollTop - scrollTop)).toBeLessThan(5);
      expect(Math.abs(back.scrollLeft - 40)).toBeLessThan(5);
    });
  });

  it("works for a position inside a gap", () => {
    const one = layoutPages(sizes, 1, GAP);
    const scrollTop = one[10].top - 4 - 350; // centre 4px above page 11
    const back = roundTrip({ scrollTop, scrollLeft: 0 });
    expect(Math.abs(back.scrollTop - scrollTop)).toBeLessThan(5);
  });

  it("works near the last page", () => {
    const one = layoutPages(sizes, 1, GAP);
    const last = one[one.length - 1];
    const scrollTop = last.top + last.height / 2 - 350; // middle of the last page
    const back = roundTrip({ scrollTop, scrollLeft: 40 });
    expect(Math.abs(back.scrollTop - scrollTop)).toBeLessThan(5);
  });
});

describe("near the last page", () => {
  const sizes = Array(30).fill(A4);
  const view = { width: 500, height: 700 };

  it("stays on the last page when zooming at the very bottom", () => {
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 2, GAP);
    const bottom = contentSize(one, view.width, GAP).height - view.height;
    const result = move(one, two, { scrollTop: bottom, scrollLeft: 0 }, view);
    const max = contentSize(two, view.width, GAP).height - view.height;
    expect(result.scrollTop).toBeLessThanOrEqual(max);
    expect(currentPage(two, result.scrollTop, view.height)).toBe(30);
  });

  it("restores the gap below the last page", () => {
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 2, GAP);
    const last = one[one.length - 1];
    // centre 6px below the last page
    const result = move(
      one,
      two,
      { scrollTop: last.top + last.height + 6 - 350, scrollLeft: 0 },
      view,
    );
    const lastTwo = two[two.length - 1];
    const wanted = lastTwo.top + lastTwo.height + 6 - 350;
    const max = contentSize(two, view.width, GAP).height - view.height;
    expect(result.scrollTop).toBeCloseTo(Math.min(wanted, max), 6);
  });
});

describe("width changes (rotation, fit-width)", () => {
  const sizes = Array(40).fill(A4);

  it("keeps the same part of the page when the fit-width scale changes", () => {
    const portrait = { width: 400, height: 800 };
    const landscape = { width: 800, height: 400 };
    const a = layoutPages(sizes, fitWidth(595, portrait.width), GAP);
    const b = layoutPages(sizes, fitWidth(595, landscape.width), GAP);
    const start = { scrollTop: a[7].top + a[7].height * 0.4 - portrait.height / 2, scrollLeft: 0 };
    const before = captureAnchor(a, { ...start, ...portrait }, GAP);
    const after = move(a, b, start, portrait, landscape);
    const now = captureAnchor(b, { ...after, ...landscape }, GAP);
    expect(before.index).toBe(7);
    expect(now.index).toBe(7);
    expect(now.fraction).toBeCloseTo(0.4, 2);
  });

  it("round-trips portrait to landscape and back", () => {
    const portrait = { width: 400, height: 800 };
    const landscape = { width: 800, height: 400 };
    const a = layoutPages(sizes, fitWidth(595, portrait.width), GAP);
    const b = layoutPages(sizes, fitWidth(595, landscape.width), GAP);
    const start = { scrollTop: 15000, scrollLeft: 0 };
    const there = move(a, b, start, portrait, landscape);
    const back = move(b, a, there, landscape, portrait);
    expect(Math.abs(back.scrollTop - start.scrollTop)).toBeLessThan(5);
  });

  it("keeps the horizontal centre when only the width changes", () => {
    const layout = layoutPages(sizes, 2, GAP); // pages 1190 wide
    const narrow = { width: 500, height: 700 };
    const wide = { width: 900, height: 700 };
    const start = { scrollTop: 3000, scrollLeft: 300 }; // centre x = 550, page centre 595
    const after = move(layout, layout, start, narrow, wide);
    // centre stays 45px left of the page centre: 550 -> scrollLeft 100
    expect(after.scrollLeft).toBeCloseTo(100, 6);
  });

  it("centres everything when the view becomes wider than the pages", () => {
    const layout = layoutPages(sizes, 1, GAP); // 595 wide
    const after = move(
      layout,
      layout,
      { scrollTop: 3000, scrollLeft: 50 },
      { width: 400, height: 700 },
      { width: 1000, height: 700 },
    );
    expect(after.scrollLeft).toBe(0);
  });
});

describe("viewport resize", () => {
  const layout = layoutPages(Array(10).fill(A4), 1, GAP);

  it("keeps the centre of the view when the height changes", () => {
    const after = move(
      layout,
      layout,
      { scrollTop: 2000, scrollLeft: 0 },
      { width: 400, height: 600 },
      { width: 400, height: 300 },
    );
    // centre y was 2300; with a 300px view the top edge moves to 2150
    expect(after.scrollTop).toBe(2150);
  });

  it("keeps the centre of the view when the height grows", () => {
    const after = move(
      layout,
      layout,
      { scrollTop: 2000, scrollLeft: 0 },
      { width: 400, height: 600 },
      { width: 400, height: 1000 },
    );
    expect(after.scrollTop).toBe(1800);
  });

  it("changes nothing when the view size is the same", () => {
    const view = { width: 400, height: 600 };
    const after = move(layout, layout, { scrollTop: 1234.5, scrollLeft: 17 }, view);
    expect(after.scrollTop).toBeCloseTo(1234.5, 8);
    expect(after.scrollLeft).toBeCloseTo(17, 8);
  });
});

describe("edge cases", () => {
  it("does not jump when the whole document fits in the view", () => {
    const view = { width: 800, height: 2000 };
    const one = layoutPages([A4, A4], 0.5, GAP);
    const two = layoutPages([A4, A4], 1, GAP);
    expect(move(one, two, { scrollTop: 0, scrollLeft: 0 }, view).scrollTop).toBe(0);
  });

  it("handles short pages (shorter than the view)", () => {
    const sizes = Array(12).fill({ width: 300, height: 100 });
    const view = { width: 400, height: 600 };
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 3, GAP);
    const start = { scrollTop: 400, scrollLeft: 0 };
    const there = move(one, two, start, view);
    const back = move(two, one, there, view);
    expect(Math.abs(back.scrollTop - start.scrollTop)).toBeLessThan(5);
  });

  it("handles pages that round down to nothing", () => {
    const sizes = [{ width: 1, height: 1 }, A4];
    const one = layoutPages(sizes, 0.5, GAP);
    const two = layoutPages(sizes, 4, GAP);
    const result = move(one, two, { scrollTop: 0, scrollLeft: 0 }, { width: 400, height: 300 });
    expect(Number.isFinite(result.scrollTop)).toBe(true);
    expect(Number.isFinite(result.scrollLeft)).toBe(true);
  });

  it("handles positions right on page boundaries", () => {
    const one = layoutPages([A4, A4, A4], 1, GAP);
    const two = layoutPages([A4, A4, A4], 1.5, GAP);
    const view = { width: 400, height: 600 };
    [one[1].top, one[1].top + one[1].height - 1, one[1].top + one[1].height].forEach((y) => {
      const start = { scrollTop: y - 300, scrollLeft: 0 };
      const there = move(one, two, start, view);
      const back = move(two, one, there, view);
      expect(Math.abs(back.scrollTop - start.scrollTop)).toBeLessThan(3);
    });
  });
});

describe("page changes during relayout", () => {
  // The viewer restores the anchor and then ignores the scroll event it
  // caused, so the page only changes when the reader scrolls. These check
  // the numbers that decision relies on: the restored position stays on the
  // same page the reader was looking at.
  it("keeps the centre of the view on the same page after zooming", () => {
    const sizes = Array(20).fill(A4);
    const view = { width: 500, height: 700 };
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 3, GAP);
    const start = { scrollTop: one[9].top + 100 - 350, scrollLeft: 0 };
    const after = move(one, two, start, view);
    const centre = after.scrollTop + view.height / 2;
    expect(centre).toBeGreaterThanOrEqual(two[9].top);
    expect(centre).toBeLessThan(two[9].top + two[9].height);
  });
});
describe("reading position regressions", () => {
  it("keeps text at the centre even if the entire page used to fit", () => {
    const one = layoutPages([A4], 1, GAP);
    const two = layoutPages([A4], 2, GAP);
    const view = { width: 800, height: 1000 };
    const result = move(one, two, { scrollTop: 0, scrollLeft: 0 }, view);
    expect(result.scrollTop).toBeCloseTo(490);
    expect(result.scrollLeft).toBeCloseTo(195);
  });

  it("uses the widest page for centring but the active page for zoom", () => {
    const sizes = [LANDSCAPE, A4];
    const view = { width: 400, height: 500 };
    const one = layoutPages(sizes, 1, GAP);
    const two = layoutPages(sizes, 1.25, GAP);
    const result = move(one, two, { scrollTop: one[1].top + 200, scrollLeft: 321 }, view);
    expect(result.scrollLeft).toBeCloseTo(1052 / 2 + (100 / 595) * 743 - 200);
  });

  it("returns to a non-preset fit scale after five zoom clicks each way", () => {
    const origin = fitWidth(595, 583);
    let scale = origin;
    for (let i = 0; i < 5; i++) scale = zoomStep(scale, zoomIn(scale), origin);
    expect(scale).toBe(3);
    for (let i = 0; i < 5; i++) scale = zoomStep(scale, zoomOut(scale), origin);
    expect(scale).toBe(origin);
    expect(zoomStep(scale, zoomOut(scale), origin)).toBe(0.75);
  });

  it("returns to a non-preset numeric zoom after zoomIn then zoomOut", () => {
    const origin = 1.37;
    const up = zoomStep(origin, zoomIn(origin), origin);
    expect(up).toBe(1.5);
    expect(zoomStep(up, zoomOut(up), origin)).toBe(origin);
  });

  it("preserves both axes on the last page of 501 mixed pages with integer scrolling", () => {
    const sizes = Array.from({ length: 501 }, (_, i) => (i % 2 ? LANDSCAPE : A4));
    const view = { width: 450, height: 420 };
    let layout = layoutPages(sizes, 1);
    const start = { scrollTop: layout[500].top + 400, scrollLeft: 190 };
    let position = start;
    for (const scale of [1.25, 1.5, 2, 3, 4, 3, 2, 1.5, 1.25, 1]) {
      const anchor = captureAnchor(layout, { ...view, ...position });
      expect(anchor.index).toBe(500);
      layout = layoutPages(sizes, scale);
      const result = restoreAnchor(layout, anchor, view);
      position = {
        scrollTop: Math.round(result.scrollTop),
        scrollLeft: Math.round(result.scrollLeft),
      };
    }
    expect(Math.abs(position.scrollTop - start.scrollTop)).toBeLessThanOrEqual(3);
    expect(Math.abs(position.scrollLeft - start.scrollLeft)).toBeLessThanOrEqual(3);
  });
});

describe("cappedPixelRatio", () => {
  it("keeps devicePixelRatio unchanged under the pixel and dimension caps", () => {
    expect(cappedPixelRatio(500, 700, 3)).toBe(3);
    expect(cappedPixelRatio(595, 842, 1)).toBe(1);
  });

  it("caps the ratio when width * height * dpr^2 exceeds maxPixels", () => {
    // A4 at 400% on a 3x phone: 2380 * 3368 * 9 is about 72.1M pixels.
    const width = 2380;
    const height = 3368;
    const ratio = cappedPixelRatio(width, height, 3);

    expect(ratio).toBeLessThan(3);
    expect(Math.floor(width * ratio) * Math.floor(height * ratio)).toBeLessThanOrEqual(
      MAX_CANVAS_PIXELS,
    );
    expect(Math.floor(Math.max(width, height) * ratio)).toBeLessThanOrEqual(MAX_CANVAS_DIMENSION);
  });

  it("caps the ratio when a single side exceeds maxDimension even if area is under maxPixels", () => {
    // 200 * 2000 * 9 = 3.6M <= 4M, but 2000 * 3 = 6000 > 4096.
    const width = 200;
    const height = 2000;
    const ratio = cappedPixelRatio(width, height, 3);

    expect(ratio).toBeCloseTo(MAX_CANVAS_DIMENSION / height);
    expect(Math.floor(height * ratio)).toBeLessThanOrEqual(MAX_CANVAS_DIMENSION);
  });

  it("handles zero-sized pages safely", () => {
    expect(cappedPixelRatio(0, 842, 3)).toBe(3);
  });
});

describe("visiblePageRect", () => {
  const page = { left: 0, top: 100, width: 2000, height: 3000 };

  it("returns null when the page is outside the viewport", () => {
    expect(visiblePageRect(page, { left: 0, top: 3200, width: 400, height: 800 })).toBeNull();
    expect(visiblePageRect(page, { left: 2100, top: 100, width: 400, height: 800 })).toBeNull();
  });

  it("returns the intersection in page-local CSS coordinates", () => {
    expect(visiblePageRect(page, { left: 300, top: 500, width: 400, height: 800 })).toEqual({
      left: 300,
      top: 400,
      width: 400,
      height: 800,
    });
  });

  it("clamps partial overlap to page bounds", () => {
    expect(visiblePageRect(page, { left: -20, top: 60, width: 400, height: 800 })).toEqual({
      left: 0,
      top: 0,
      width: 380,
      height: 760,
    });
  });
});

describe("pinch and wheel zoom math", () => {
  it("computes distance and midpoint between two touch points", () => {
    expect(pinchMetrics({ x: 100, y: 200 }, { x: 160, y: 280 })).toEqual({
      distance: 100,
      center: { x: 130, y: 240 },
    });
  });

  it("scales proportionally and clamps between 50% and 400%", () => {
    expect(pinchScale(1, 100, 137)).toBeCloseTo(1.37);
    expect(pinchScale(1, 100, 10)).toBe(0.5);
    expect(pinchScale(2, 100, 300)).toBe(4);
    expect(pinchScale(1.2, 0, 100)).toBe(1.2);
    expect(clampScale(0.2)).toBe(0.5);
    expect(clampScale(5)).toBe(4);
  });

  it("computes smooth wheel zoom steps within bounds", () => {
    const zoomedIn = wheelZoomScale(1, -100);
    expect(zoomedIn).toBeGreaterThan(1);
    expect(zoomedIn).toBeLessThan(1.5);

    const zoomedOut = wheelZoomScale(1, 100);
    expect(zoomedOut).toBeLessThan(1);
    expect(zoomedOut).toBeGreaterThan(0.5);

    expect(wheelZoomScale(4, -500)).toBe(4);
    expect(wheelZoomScale(0.5, 500)).toBe(0.5);
  });

  it("anchors at focusX/focusY via captureAnchor and restoreAnchor when zooming", () => {
    const at1x = layoutPages([{ width: 1000, height: 1000 }], 1);
    const at2x = layoutPages([{ width: 1000, height: 1000 }], 2);
    const anchor = captureAnchor(at1x, {
      width: 800,
      height: 800,
      scrollLeft: 200,
      scrollTop: 300,
      focusX: 100,
      focusY: 200,
    });
    expect(restoreAnchor(at2x, anchor, { width: 800, height: 800 })).toEqual({
      scrollLeft: 500,
      scrollTop: 788,
    });
  });
});

describe("wholePage", () => {
  it.each([
    [1, 1],
    [7, 7],
    [2.5, 3],
    [2.4, 2],
    ["3", 3],
    [" 12 ", 12],
    ["2.5", 3],
    [0, 0],
    [-3, -3],
  ])("keeps or rounds the number in %j", (value, page) => {
    expect(wholePage(value)).toBe(page);
  });

  it.each([NaN, Infinity, -Infinity, "abc", "", " ", null, undefined, true, {}, []])(
    "falls back to page 1 for %j",
    (value) => {
      expect(wholePage(value)).toBe(1);
    },
  );
});
