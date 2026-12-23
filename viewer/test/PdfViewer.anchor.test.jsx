// @vitest-environment jsdom
import { fireEvent } from "@testing-library/react";
import React from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PdfViewer from "../src/PdfViewer.jsx";
import { fitWidth, layoutPages } from "../src/layout.js";

vi.mock("../src/useDocument.js", () => ({ default: (url) => ({ pdf: url }) }));
vi.mock("../src/usePageSizes.js", () => ({ default: () => sizes }));
vi.mock("../src/PdfPage.jsx", () => ({ default: () => null }));
vi.mock("../src/Toolbar.jsx", () => ({
  default: ({ page, onNext, onPrevious, onGoToPage, onZoomIn, onZoomOut }) => (
    <div>
      <span className="ptk-page-number">{page}</span>
      <button id="go" onClick={() => onGoToPage(goTo)}>
        Go
      </button>
      <button id="next" onClick={onNext}>
        Next
      </button>
      <button id="prev" onClick={onPrevious}>
        Previous
      </button>
      <button id="plus" onClick={onZoomIn}>
        +
      </button>
      <button id="minus" onClick={onZoomOut}>
        -
      </button>
    </div>
  ),
}));

const sizes = Array.from({ length: 121 }, (_, i) =>
  i % 2 ? { width: 842, height: 595 } : { width: 595, height: 842 },
);
const onPageChange = vi.fn();
let host, root, el, width, height, resize, goTo;

function render(url, initialPage) {
  flushSync(() =>
    root.render(<PdfViewer url={url} initialPage={initialPage} onPageChange={onPageChange} />),
  );
  el = host.querySelector(".ptk-scroll");
}

function scroll() {
  fireEvent.scroll(el);
}

function click(id) {
  flushSync(() => host.querySelector("#" + id).click());
  scroll();
}

beforeEach(() => {
  width = 619;
  height = 420;
  vi.spyOn(Element.prototype, "clientWidth", "get").mockImplementation(() => width);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(() => height);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(measure) {
        this.measure = measure;
      }
      observe(element) {
        if (element.classList.contains("ptk-scroll")) resize = () => flushSync(this.measure);
      }
      disconnect() {}
    },
  );
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  onPageChange.mockClear();
  render("one.pdf", 7);
});

afterEach(() => {
  flushSync(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("PdfViewer reading position", () => {
  it("applies initialPage once per URL and reports navigation only once", () => {
    const layout = layoutPages(sizes, 1);
    expect(el.scrollTop).toBe(layout[6].top - 12);
    scroll();
    click("next");
    expect(el.scrollTop).toBe(layout[7].top - 12);
    click("prev");
    render("two.pdf", 3);
    scroll();
    expect(el.scrollTop).toBe(layout[2].top - 12);
    expect(onPageChange.mock.calls).toEqual([[7], [8], [7], [3]]);
  });

  // What an app gets from a URL: Number("2.5"), Number("abc"), the text itself.
  it.each([
    [2.5, 3],
    [NaN, 1],
    ["3", 3],
    [Infinity, 1],
    [-Infinity, 1],
    ["abc", 1],
    [null, 1],
  ])("opens at a whole page when initialPage is %s", (initialPage, page) => {
    render("other.pdf", initialPage);
    scroll();
    expect(el).not.toBeNull();
    expect(el.scrollTop).toBe(layoutPages(sizes, 1)[page - 1].top - 12);
    expect(host.querySelector(".ptk-page-number").textContent).toBe(String(page));
  });

  it.each([
    [2.5, 3],
    [NaN, 1],
    ["3", 3],
    [Infinity, 1],
  ])("goes to a whole page when asked for page %s", (asked, page) => {
    goTo = asked;
    click("go");
    expect(host.querySelector(".ptk-scroll")).not.toBeNull();
    expect(el.scrollTop).toBe(layoutPages(sizes, 1)[page - 1].top - 12);
    expect(onPageChange.mock.calls.at(-1)).toEqual([page]);
  });

  it("preserves the last page through five clicks each way without extra notifications", () => {
    const last = layoutPages(sizes, 1)[120];
    el.scrollTop = last.top + 400;
    el.scrollLeft = 160;
    scroll();
    expect(onPageChange.mock.calls).toEqual([[7], [121]]);
    for (let i = 0; i < 5; i++) click("plus");
    expect(el.scrollTop).toBeCloseTo(layoutPages(sizes, 4)[120].top + 610 * 4 - 210);
    for (let i = 0; i < 5; i++) click("minus");
    expect(el.scrollTop).toBeCloseTo(last.top + 400);
    expect(el.scrollLeft).toBeCloseTo(160);
    expect(onPageChange.mock.calls).toEqual([[7], [121]]);
    el.scrollTop = 0;
    scroll();
    expect(onPageChange.mock.calls).toEqual([[7], [121], [1]]);
  });

  it.each(["rotation", "zoom out"])(
    "keeps the toolbar and onPageChange in sync across %s and the next scroll",
    (action) => {
      // The centre is 80px into page 4, so the one-third line is 10px into it.
      el.scrollTop = layoutPages(sizes, 1)[3].top + 80 - height / 2;
      scroll();
      const toolbarPage = () => host.querySelector(".ptk-page-number").textContent;
      expect(toolbarPage()).toBe("4");
      expect(onPageChange.mock.calls).toEqual([[7], [4]]);

      if (action === "rotation") {
        width = 390;
        height = 760;
        resize();
        scroll();
      } else {
        click("minus");
      }

      // The line is now on page 3. Only a reader scroll should change the page.
      expect(toolbarPage()).toBe("4");
      expect(onPageChange.mock.calls).toEqual([[7], [4]]);
      el.scrollTop += 1;
      scroll();
      expect(toolbarPage()).toBe("3");
      expect(onPageChange.mock.calls).toEqual([[7], [4], [3]]);
    },
  );

  it("ignores a temporary scroll clamp before a resize and handles height-only changes", () => {
    const box = layoutPages(sizes, 1)[20];
    el.scrollTop = box.top + box.height * 0.6 - height / 2;
    scroll();
    width = 390;
    height = 760;
    el.scrollTop = 0;
    scroll();
    resize();
    scroll();
    const next = layoutPages(sizes, fitWidth(595, width))[20];
    expect(el.scrollTop).toBeCloseTo(next.top + next.height * 0.6 - 380);
    height = 400;
    resize();
    scroll();
    expect(el.scrollTop).toBeCloseTo(next.top + next.height * 0.6 - 200);
    expect(onPageChange.mock.calls).toEqual([[7], [21]]);
  });

  it("starts a fresh anchor after the reader pans horizontally", () => {
    click("plus");
    el.scrollLeft = 180;
    scroll();
    click("plus");
    const before = layoutPages(sizes, 1.25);
    const after = layoutPages(sizes, 1.5);
    const dx = 180 + width / 2 - before[1].width / 2;
    expect(el.scrollLeft).toBeCloseTo(
      after[1].width / 2 + (dx * after[6].width) / before[6].width - width / 2,
    );
    expect(onPageChange.mock.calls).toEqual([[7]]);
  });

  it("captures the latest DOM position even when the scroll event has not fired yet", () => {
    const before = layoutPages(sizes, 1);
    el.scrollTop = before[6].top + 410;
    el.scrollLeft = 90;
    click("plus");
    const after = layoutPages(sizes, 1.25);
    expect(el.scrollTop).toBeCloseTo(
      after[6].top + (620 * after[6].height) / before[6].height - 210,
    );
    expect(onPageChange.mock.calls).toEqual([[7]]);
  });

  it("keeps the same pixel inside a gap through zoom and resize", () => {
    const before = layoutPages(sizes, 1);
    el.scrollTop = before[7].top - 4 - height / 2;
    scroll();
    click("plus");
    const after = layoutPages(sizes, 1.25);
    expect(el.scrollTop + height / 2).toBe(after[7].top - 4);
    height = 600;
    resize();
    scroll();
    expect(el.scrollTop + height / 2).toBe(after[7].top - 4);
    expect(onPageChange.mock.calls).toEqual([[7]]);
  });
});
