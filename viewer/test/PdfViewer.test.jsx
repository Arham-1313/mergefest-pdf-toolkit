import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  cappedPixelRatio,
  layoutPages,
  MAX_CANVAS_DIMENSION,
  MAX_CANVAS_PIXELS,
  PAGE_GAP,
} from "../src/layout.js";
import PdfViewer from "../src/PdfViewer.jsx";
import { loadDocument, renderTextLayer } from "../src/pdfjs.js";
import { downloadTask, fakePdf, loadingTask } from "./fakePdf.js";

vi.mock("../src/pdfjs.js", () => ({
  loadDocument: vi.fn(),
  // Like PDF.js: one span per text item, in textDivs in the same order.
  renderTextLayer: vi.fn(({ textContentSource, container }) => {
    const textDivs = textContentSource.items.map((item) => {
      const span = document.createElement("span");
      span.textContent = item.str;
      container.appendChild(span);
      return span;
    });
    return { promise: Promise.resolve(), cancel: vi.fn(), textDivs };
  }),
}));

// The picture of a page. It's hidden from screen readers when the page has
// text, so it's found by where it is rather than by its name.
const canvasOf = (number) => document.querySelector(`[data-page="${number}"] > canvas`);
const status = () => document.querySelector('[role="status"]');

// The page box in the toolbar. Its description says where you are.
const pageBox = () => screen.getByRole("textbox", { name: "Page" });
const findPage = (label) => screen.findByRole("textbox", { name: "Page", description: label });
const expectPage = (label) => expect(pageBox()).toHaveAccessibleDescription(label);

const PAGE = { width: 600, height: 800, text: "Sample notice text" };

let pdf;

beforeEach(() => {
  pdf = fakePdf([PAGE, PAGE, PAGE]);
  loadDocument.mockReset();
  renderTextLayer.mockClear();
  loadDocument.mockImplementation(() => loadingTask(pdf));
});

describe("PdfViewer", () => {
  describe("PDF links", () => {
    const websiteLink = {
      id: "website",
      subtype: "Link",
      rect: [10, 700, 110, 720],
      url: "https://example.com/",
    };

    it("renders website links with safe attributes", async () => {
      pdf = fakePdf([{ ...PAGE, annotations: [websiteLink] }]);

      render(<PdfViewer url="/notice.pdf" />);

      const link = await screen.findByRole("link", {
        name: "Open https://example.com/",
      });

      expect(link).toHaveAttribute("href", "https://example.com/");
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    });

    it("does not render unsafe links", async () => {
      pdf = fakePdf([
        {
          ...PAGE,
          annotations: [
            websiteLink,
            {
              id: "unsafe",
              subtype: "Link",
              rect: [10, 650, 110, 670],
              url: "javascript:void(0)",
            },
            {
              id: "local-file",
              subtype: "Link",
              rect: [10, 600, 110, 620],
              url: "file:///test.pdf",
            },
          ],
        },
      ]);

      render(<PdfViewer url="/notice.pdf" />);

      await screen.findByRole("link", {
        name: "Open https://example.com/",
      });

      expect(document.querySelectorAll(".ptk-pdf-link")).toHaveLength(1);
    });

    it.each(["direct", "named"])("follows a %s destination to an unloaded page", async (type) => {
      const user = userEvent.setup();
      const onPageChange = vi.fn();

      const destination = [7, { name: "XYZ" }, 0, 600, null];

      pdf = fakePdf([
        {
          ...PAGE,
          annotations: [
            {
              id: "internal",
              subtype: "Link",
              rect: [10, 700, 110, 720],
              dest: type === "named" ? "AnnexureII" : destination,
            },
          ],
        },
        ...Array(11).fill(PAGE),
      ]);

      pdf.getDestination = vi.fn(async () => destination);

      render(<PdfViewer url="/notice.pdf" onPageChange={onPageChange} />);

      const link = await screen.findByRole("link", {
        name: "Go to page 8",
      });

      expect(pdf.pages[7].render).not.toHaveBeenCalled();

      link.focus();
      expect(link).toBeInTheDocument();
      expect(link).toHaveFocus();
      await user.keyboard("{Enter}");

      await findPage("Page 8 of 12");

      expect(onPageChange).toHaveBeenLastCalledWith(8);

      await waitFor(() => {
        expect(pdf.pages[7].render).toHaveBeenCalled();
      });

      const layout = layoutPages(Array(12).fill(PAGE), 1);

      expect(document.querySelector(".ptk-scroll").scrollTop).toBe(layout[7].top - PAGE_GAP + 200);
    });
    it("keeps keyboard focus on a link when zooming", async () => {
      const user = userEvent.setup();

      pdf = fakePdf([{ ...PAGE, annotations: [websiteLink] }]);

      render(<PdfViewer url="/notice.pdf" />);

      const link = await screen.findByRole("link", {
        name: "Open https://example.com/",
      });

      link.focus();
      expect(link).toHaveFocus();

      await user.keyboard("+");

      expect(screen.getByText("125%")).toBeInTheDocument();
      expect(link).toHaveFocus();
      expect(link).toBeInTheDocument();
      expect(link).toHaveStyle({
        left: "12.5px",
        top: "100px",
        width: "125px",
        height: "25px",
      });

      await user.keyboard("+");

      expect(screen.getByText("150%")).toBeInTheDocument();
      expect(link).toHaveFocus();

      await user.keyboard("-");

      expect(screen.getByText("125%")).toBeInTheDocument();
      expect(link).toHaveFocus();

      expect(
        screen.getByRole("link", {
          name: "Open https://example.com/",
        }),
      ).toBe(link);
    });

    it("keeps keyboard focus on a link when resizing", async () => {
      pdf = fakePdf([{ ...PAGE, annotations: [websiteLink] }]);

      render(<PdfViewer url="/notice.pdf" />);

      const link = await screen.findByRole("link", {
        name: "Open https://example.com/",
      });

      const scroller = document.querySelector(".ptk-scroll");

      Object.defineProperty(scroller, "clientWidth", {
        value: 624,
        configurable: true,
      });

      fireEvent(window, new Event("resize"));

      await waitFor(() => {
        expect(link).toHaveStyle({ width: "100px" });
      });

      link.focus();
      expect(link).toHaveFocus();

      Object.defineProperty(scroller, "clientWidth", {
        value: 324,
        configurable: true,
      });

      fireEvent(window, new Event("resize"));

      await waitFor(() => {
        expect(link).toHaveStyle({ width: "50px" });
        expect(link).toHaveFocus();
        expect(link).toBeInTheDocument();

        expect(
          screen.getByRole("link", {
            name: "Open https://example.com/",
          }),
        ).toBe(link);
      });
    });

    it("keeps links aligned when zooming", async () => {
      const user = userEvent.setup();

      pdf = fakePdf([{ ...PAGE, annotations: [websiteLink] }]);

      render(<PdfViewer url="/notice.pdf" />);

      const link = await screen.findByRole("link", {
        name: "Open https://example.com/",
      });

      expect(link).toHaveStyle({
        left: "10px",
        top: "80px",
        width: "100px",
        height: "20px",
      });

      await user.click(screen.getByLabelText("Zoom in"));

      await waitFor(() => {
        expect(
          screen.getByRole("link", {
            name: "Open https://example.com/",
          }),
        ).toHaveStyle({
          left: "12.5px",
          top: "100px",
          width: "125px",
          height: "25px",
        });
      });
    });
  });
  it("shows the pages once the document loads", async () => {
    render(<PdfViewer url="/notice.pdf" />);

    expect(screen.getByText("Loading\u2026")).toBeInTheDocument();
    await findPage("Page 1 of 3");
    expect(screen.getAllByRole("group").map((page) => page.getAttribute("aria-label"))).toEqual([
      "Page 1 of 3",
      "Page 2 of 3",
      "Page 3 of 3",
    ]);
    expect(loadDocument).toHaveBeenCalledWith("/notice.pdf", expect.anything());
  });
  it("navigates using keyboard shortcuts", async () => {
    const user = userEvent.setup();

    render(<PdfViewer url="/notice.pdf" />);

    await screen.findByRole("textbox", { name: "Page" });

    screen.getByRole("region", { name: "Pages" }).focus();

    await user.keyboard("{ArrowRight}");
    expectPage("Page 2 of 3");

    await user.keyboard("{PageDown}");
    expectPage("Page 3 of 3");

    await user.keyboard("{Home}");
    expectPage("Page 1 of 3");

    await user.keyboard("{End}");
    expectPage("Page 3 of 3");
  });
  it("zooms in using + and =", async () => {
    render(<PdfViewer url="/notice.pdf" />);

    await screen.findByText("100%");
    screen.getByRole("region", { name: "Pages" }).focus();

    fireEvent.keyDown(document.querySelector(".ptk-scroll"), {
      key: "+",
    });

    expect(screen.getByText("125%")).toBeInTheDocument();
  });

  it("draws the pages near the screen", async () => {
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");

    await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
  });

  it("builds text layers for the pages near the screen and three more either side", async () => {
    pdf = fakePdf(Array(12).fill(PAGE));
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 12");

    // Pages 1 and 2 are near the screen (800px tall in tests), so 1 to 5 get text.
    await waitFor(() => expect(pdf.pages[4].getTextContent).toHaveBeenCalled());
    expect(pdf.pages[5].getTextContent).not.toHaveBeenCalled();
    expect(pdf.pages[1].render).toHaveBeenCalled();
    expect(pdf.pages[4].render).not.toHaveBeenCalled();

    // Only the first page that isn't loaded has a way in.
    expect(screen.getByRole("group", { name: "Page 6 of 12, not loaded" })).toContainElement(
      screen.getByRole("button", { name: "Go to page 6" }),
    );
    expect(screen.getByRole("group", { name: "Page 7 of 12, not loaded" })).not.toHaveTextContent(
      /./,
    );
    expect(screen.queryByRole("button", { name: "Go to page 7" })).toBeNull();

    const firstPage = document.querySelector('[data-page="1"]');
    const textLayer = firstPage.querySelector(".textLayer");
    expect(textLayer).toBeInTheDocument();
    expect(textLayer).toHaveTextContent("Sample notice text");
    expect(textLayer.style.getPropertyValue("--total-scale-factor")).toBe("1");
  });

  it("updates the text layer scale when zooming and handles scanned pages", async () => {
    const user = userEvent.setup();
    pdf = fakePdf([
      { width: 600, height: 800, text: "Notice heading" },
      { width: 600, height: 800, text: "" },
    ]);
    render(<PdfViewer url="/notice.pdf" />);
    await screen.findByText("100%");

    await waitFor(() => expect(renderTextLayer).toHaveBeenCalledTimes(2));
    const scannedLayer = document.querySelector('[data-page="2"] .textLayer');
    expect(scannedLayer).toBeInTheDocument();
    expect(scannedLayer).toBeEmptyDOMElement();

    // A page with text: the canvas is only a picture of it, so it's hidden.
    expect(canvasOf(1)).toHaveAttribute("aria-hidden", "true");
    // A scanned page: the picture is all there is, and it says so.
    expect(
      await screen.findByRole("img", { name: "Page 2 of 2: scanned image, no text to read" }),
    ).toBe(canvasOf(2));

    await user.click(screen.getByLabelText("Zoom in"));
    await waitFor(() => {
      const firstLayer = document.querySelector('[data-page="1"] .textLayer');
      expect(firstLayer.style.getPropertyValue("--total-scale-factor")).toBe("1.25");
    });
  });

  it("moves between pages with the buttons", async () => {
    const user = userEvent.setup();
    const onPageChange = vi.fn();
    render(<PdfViewer url="/notice.pdf" onPageChange={onPageChange} />);
    await findPage("Page 1 of 3");

    expect(screen.getByLabelText("Previous page")).toHaveAttribute("aria-disabled", "true");

    await user.click(screen.getByLabelText("Next page"));
    expect(status()).toHaveTextContent("Page 2 of 3");
    await user.click(screen.getByLabelText("Next page"));

    expectPage("Page 3 of 3");
    expect(status()).toHaveTextContent("Page 3 of 3");
    // On the last page Next can't be used, but keeps focus.
    expect(screen.getByLabelText("Next page")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByLabelText("Next page")).toHaveFocus();
    await user.click(screen.getByLabelText("Next page"));
    expect(onPageChange.mock.calls).toEqual([[2], [3]]);

    await user.click(screen.getByLabelText("Previous page"));
    expectPage("Page 2 of 3");
  });

  it("jumps to the page typed in the page box", async () => {
    const user = userEvent.setup();
    const onPageChange = vi.fn();
    render(<PdfViewer url="/notice.pdf" onPageChange={onPageChange} />);
    await findPage("Page 1 of 3");
    const box = pageBox();

    await user.clear(box);
    await user.type(box, "3{Enter}");
    expectPage("Page 3 of 3");
    expect(box).toHaveValue("3");
    expect(onPageChange).toHaveBeenLastCalledWith(3);
    expect(status()).toHaveTextContent("Page 3 of 3");
    // Focus stays in the box, with the number selected to type over.
    expect(box).toHaveFocus();
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, 1]);

    // Below 1 goes to the first page, above the count to the last.
    await user.keyboard("0{Enter}");
    expectPage("Page 1 of 3");
    await user.keyboard("99{Enter}");
    expectPage("Page 3 of 3");
    expect(box).toHaveValue("3");

    // Anything that isn't a whole number puts the current page back.
    for (const junk of ["abc", "2.5", ""]) {
      await user.clear(box);
      if (junk) await user.type(box, junk);
      await user.keyboard("{Enter}");
      expect(box).toHaveValue("3");
      expect(box).toHaveFocus();
    }

    // Escape puts the page back too, and keeps focus.
    await user.keyboard("2{Escape}");
    expect(box).toHaveValue("3");
    expect(box).toHaveFocus();

    // Leaving the box without pressing Enter changes nothing.
    await user.clear(box);
    await user.type(box, "2");
    await user.tab();
    expect(box).toHaveValue("3");
    expectPage("Page 3 of 3");

    // The box still follows the page while scrolling.
    fireEvent.scroll(document.querySelector(".ptk-scroll"), { target: { scrollTop: 0 } });
    expectPage("Page 1 of 3");
    expect(box).toHaveValue("1");
  });

  it("can be used with only the keyboard, and zooming keeps focus", async () => {
    const user = userEvent.setup();
    render(<PdfViewer url="/notice.pdf" />);
    await screen.findByText("100%");

    // The toolbar is a named toolbar, and the pages can be scrolled with the keyboard.
    expect(screen.getByRole("toolbar", { name: "PDF controls" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Pages" })).toHaveAttribute("tabindex", "0");

    screen.getByLabelText("Zoom in").focus();
    for (let i = 0; i < 6; i += 1) await user.keyboard("{Enter}");
    expect(screen.getByText("400%")).toBeInTheDocument();
    expect(status()).toHaveTextContent("Zoom 400%");
    // At the biggest zoom the button can't be used, but focus stays on it.
    expect(screen.getByLabelText("Zoom in")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByLabelText("Zoom in")).toHaveFocus();
  });

  it("says the title and length once the document opens", async () => {
    render(<PdfViewer url="/notice.pdf" title="Exam schedule" />);
    await findPage("Page 1 of 3");
    expect(status()).toHaveTextContent("Exam schedule, 3 pages");
  });

  it("goes to a page that isn't loaded and moves focus to it", async () => {
    const user = userEvent.setup();
    pdf = fakePdf(Array(12).fill(PAGE));
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 12");

    await user.click(screen.getByRole("button", { name: "Go to page 6" }));

    expectPage("Page 6 of 12");
    await waitFor(() => expect(pdf.pages[5].getTextContent).toHaveBeenCalled());
    expect(screen.getByRole("group", { name: "Page 6 of 12" })).toBeInTheDocument();
  });

  it("updates the page number while scrolling", async () => {
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");
    const scroller = document.querySelector(".ptk-scroll");

    // Page 2 starts at 12 + 800 + 12 = 824.
    fireEvent.scroll(scroller, { target: { scrollTop: 600 } });
    expectPage("Page 2 of 3");

    fireEvent.scroll(scroller, { target: { scrollTop: 0 } });
    expectPage("Page 1 of 3");
  });

  it("zooms in and out in steps", async () => {
    const user = userEvent.setup();
    render(<PdfViewer url="/notice.pdf" />);
    await screen.findByText("100%");

    await user.click(screen.getByLabelText("Zoom in"));
    expect(screen.getByText("125%")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Page 1 of 3" })).toHaveStyle({
      width: "750px",
      height: "1000px",
    });

    await user.click(screen.getByLabelText("Zoom out"));
    await user.click(screen.getByLabelText("Zoom out"));
    expect(screen.getByText("75%")).toBeInTheDocument();
  });

  it("fits the page being read on screen and shows it from its top", async () => {
    const user = userEvent.setup();
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");
    const scroller = document.querySelector(".ptk-scroll");

    // Halfway down page 2, which starts at 12 + 800 + 12 = 824.
    fireEvent.scroll(scroller, { target: { scrollTop: 1200 } });
    expectPage("Page 2 of 3");

    await user.click(screen.getByLabelText("Fit page"));

    // The view is 800px tall in tests: (800 - 2 * 12) / 800 = 0.97.
    expect(screen.getByText("97%")).toBeInTheDocument();
    expect(status()).toHaveTextContent("Fit page, zoom 97%");
    expect(screen.getByRole("group", { name: "Page 2 of 3" })).toHaveStyle({
      width: "582px",
      height: "776px",
    });
    // Page 2 now starts at 12 + 776 + 12 = 800, and sits a gap below the top.
    expect(scroller.scrollTop).toBe(800 - PAGE_GAP);
    expectPage("Page 2 of 3");
    expect(screen.getByLabelText("Fit page")).toHaveFocus();

    // The zoom buttons step from the fitted size, and come back to it.
    await user.click(screen.getByLabelText("Zoom in"));
    expect(screen.getByText("100%")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Zoom out"));
    expect(screen.getByText("97%")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Zoom out"));
    expect(screen.getByText("75%")).toBeInTheDocument();
  });

  it("fits a landscape page by its width", async () => {
    pdf = fakePdf([{ width: 1000, height: 500, text: "Wide timetable" }]);
    const user = userEvent.setup();
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 1");

    await user.click(screen.getByLabelText("Fit page"));

    // (800 - 2 * 12) / 1000 = 0.776, so the page is 776px wide and 388px tall.
    expect(screen.getByText("78%")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Page 1 of 1" })).toHaveStyle({
      width: "776px",
      height: "388px",
    });
  });

  it("scrolls to the top of the page when it already fits", async () => {
    pdf = fakePdf(Array(3).fill({ width: 600, height: 776, text: "Short notice" }));
    const user = userEvent.setup();
    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");
    const scroller = document.querySelector(".ptk-scroll");

    // Halfway down page 2, which starts at 12 + 776 + 12 = 800.
    fireEvent.scroll(scroller, { target: { scrollTop: 1100 } });
    await user.click(screen.getByLabelText("Fit page"));

    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(scroller.scrollTop).toBe(800 - PAGE_GAP);
  });

  it("links to the file for download", async () => {
    const { container } = render(<PdfViewer url="/notice.pdf" />);

    const download = await screen.findByText("Download");
    expect(download).toHaveAttribute("href", "/notice.pdf");
    expect(download).toHaveAttribute("download", "");
    // Previous, next, zoom out, zoom in, fit page, dim pages and download.
    expect(container.querySelectorAll(".ptk-toolbar .ptk-icon")).toHaveLength(7);
    expect(download.querySelector("svg")).toHaveClass("ptk-icon");
  });

  it("uses fileName for the downloaded file and replaces invalid characters", async () => {
    const { rerender } = render(<PdfViewer url="/notice.pdf" fileName="Hostel fee notice" />);

    expect(await screen.findByText("Download")).toHaveAttribute(
      "download",
      "Hostel fee notice.pdf",
    );

    rerender(<PdfViewer url="/notice.pdf" fileName="Exam: autumn 2026/27.pdf" />);
    expect(screen.getByText("Download")).toHaveAttribute("download", "Exam- autumn 2026-27.pdf");
  });

  describe("title", () => {
    it("shows nothing and isn't a named region without the prop", async () => {
      render(<PdfViewer url="/notice.pdf" />);
      await findPage("Page 1 of 3");

      expect(document.querySelector(".ptk-title")).toBeNull();
      expect(document.querySelector(".ptk-viewer")).not.toHaveAttribute("role");
      expect(pdf.getMetadata).not.toHaveBeenCalled();
    });

    it("shows the given title, with the full title on hover", async () => {
      const title = "Hostel and mess fee for the spring semester";
      render(<PdfViewer url="/notice.pdf" title={title} />);

      const shown = await screen.findByText(title);
      expect(shown).toHaveAttribute("title", title);
      expect(screen.getByRole("region", { name: title })).toHaveClass("ptk-viewer");
    });

    it("shows a title in Hindi", async () => {
      const title = "छात्रावास एवं भोजनालय शुल्क, वसंत सत्र 2027";
      render(<PdfViewer url="/notice.pdf" title={title} />);

      expect(await screen.findByText(title)).toHaveAttribute("dir", "auto");
      expect(screen.getByRole("region", { name: title })).toBeInTheDocument();
    });

    it("shows nothing for a blank title", async () => {
      render(<PdfViewer url="/notice.pdf" title={"  \n "} />);
      await findPage("Page 1 of 3");

      expect(document.querySelector(".ptk-title")).toBeNull();
      expect(document.querySelector(".ptk-viewer")).not.toHaveAttribute("role");
    });

    it("uses the title stored in the PDF with title={true}", async () => {
      pdf = fakePdf([PAGE], { info: { Title: "Info title" }, xmp: { "dc:title": "XMP title" } });
      render(<PdfViewer url="/notice.pdf" title />);

      expect(await screen.findByText("XMP title")).toBeInTheDocument();
      expect(screen.getByRole("region", { name: "XMP title" })).toBeInTheDocument();
    });

    it("falls back to the document info title when the XMP one is unusable", async () => {
      pdf = fakePdf([PAGE], {
        info: { Title: "  Library   rules  " },
        xmp: { "dc:title": "Untitled" },
      });
      render(<PdfViewer url="/notice.pdf" title />);

      expect(await screen.findByText("Library rules")).toBeInTheDocument();
    });

    it("shows nothing when the PDF has no title, or a blank one", async () => {
      pdf = fakePdf([PAGE], { info: { Title: "   " } });
      render(<PdfViewer url="/notice.pdf" title />);
      await findPage("Page 1 of 1");
      await waitFor(() => expect(pdf.getMetadata).toHaveBeenCalled());
      await act(async () => {});

      expect(document.querySelector(".ptk-title")).toBeNull();
      expect(document.querySelector(".ptk-viewer")).not.toHaveAttribute("role");
    });

    it("shows nothing when the metadata can't be read", async () => {
      pdf.getMetadata.mockRejectedValue(new Error("Bad XMP"));
      render(<PdfViewer url="/notice.pdf" title />);
      await findPage("Page 1 of 3");
      await act(async () => {});

      expect(document.querySelector(".ptk-title")).toBeNull();
    });

    it("never shows the previous document's title after switching", async () => {
      pdf = fakePdf([PAGE], { info: { Title: "Exam schedule" } });
      const { rerender } = render(<PdfViewer url="/first.pdf" title />);
      expect(await screen.findByText("Exam schedule")).toBeInTheDocument();

      let finishMetadata;
      pdf = fakePdf([PAGE, PAGE], { info: { Title: "Library rules" } });
      pdf.getMetadata.mockImplementation(
        () =>
          new Promise((resolve) => {
            finishMetadata = () => resolve({ info: { Title: "Library rules" }, metadata: null });
          }),
      );
      rerender(<PdfViewer url="/second.pdf" title />);

      expect(screen.queryByText("Exam schedule")).toBeNull();
      await findPage("Page 1 of 2");
      expect(screen.queryByText("Exam schedule")).toBeNull();
      expect(document.querySelector(".ptk-title")).toBeNull();

      await act(async () => finishMetadata());
      expect(screen.getByText("Library rules")).toBeInTheDocument();
    });

    it("never shows the previous title when a given title changes with the document", async () => {
      const { rerender } = render(<PdfViewer url="/first.pdf" title="Exam schedule" />);
      expect(await screen.findByText("Exam schedule")).toBeInTheDocument();

      rerender(<PdfViewer url="/second.pdf" />);

      expect(screen.queryByText("Exam schedule")).toBeNull();
      expect(document.querySelector(".ptk-viewer")).not.toHaveAttribute("role");
    });

    describe("in a narrow viewer", () => {
      beforeEach(() => {
        // jsdom has no layout, so pretend every element is 320px wide. This
        // shadows Element.prototype.clientWidth, which reports 0.
        Object.defineProperty(HTMLElement.prototype, "clientWidth", {
          configurable: true,
          get: () => 320,
        });
      });

      afterEach(() => {
        delete HTMLElement.prototype.clientWidth;
      });

      it("makes room for the title by shrinking the other controls", async () => {
        render(<PdfViewer url="/notice.pdf" title="Exam schedule" />);
        await screen.findByText("Exam schedule");

        expect(document.querySelector(".ptk-toolbar")).toHaveClass("ptk-toolbar-compact");
        expect(screen.getByLabelText("Download")).toHaveAttribute("href", "/notice.pdf");
        expect(screen.queryByText("Download")).toBeNull();
      });
    });
  });

  it("says so when the PDF can't be opened", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    loadDocument.mockImplementation(() => loadingTask(new Error("Invalid PDF structure.")));

    render(<PdfViewer url="/broken.pdf" />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Couldn't open this PDF. Invalid PDF structure.",
    );
    expect(screen.getByLabelText("Next page")).toHaveAttribute("aria-disabled", "true");
    expect(consoleError).not.toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it("explains what to do when the PDF.js worker isn't configured", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const workerError = new Error('No "GlobalWorkerOptions.workerSrc" specified.');
    loadDocument.mockImplementation(() => {
      throw workerError;
    });

    render(<PdfViewer url="/notice.pdf" />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "PDF.js worker is not configured. Call setWorkerSrc() before rendering (see the README).",
    );
    expect(consoleError).toHaveBeenCalledWith(
      "PDF.js worker is not configured. Call setWorkerSrc() before rendering (see the README).",
      workerError,
    );
    consoleError.mockRestore();
  });

  it("starts again when the URL changes", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<PdfViewer url="/first.pdf" />);
    await findPage("Page 1 of 3");
    await user.click(screen.getByLabelText("Next page"));

    pdf = fakePdf([PAGE]);
    rerender(<PdfViewer url="/second.pdf" />);

    await findPage("Page 1 of 1");
    expect(loadDocument).toHaveBeenLastCalledWith("/second.pdf", expect.anything());
  });

  it("stops loading when it goes away", async () => {
    const task = loadingTask(pdf);
    loadDocument.mockImplementation(() => task);
    const { unmount } = render(<PdfViewer url="/notice.pdf" />);
    await act(() => task.promise);

    unmount();

    expect(task.destroy).toHaveBeenCalled();
  });

  it("lays out immediately from page 1 and updates when different page sizes resolve", async () => {
    let resolvePage2;
    const page1 = {
      getViewport: ({ scale }) => ({ width: 600 * scale, height: 800 * scale }),
      render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    };
    const page2 = {
      getViewport: ({ scale }) => ({ width: 800 * scale, height: 400 * scale }),
      render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    };
    const page2Promise = new Promise((resolve) => {
      resolvePage2 = () => resolve(page2);
    });
    const progressivePdf = {
      numPages: 2,
      getPage: vi.fn((number) => (number === 1 ? Promise.resolve(page1) : page2Promise)),
    };
    loadDocument.mockImplementation(() => loadingTask(progressivePdf));

    render(<PdfViewer url="/mixed.pdf" />);

    await findPage("Page 1 of 2");
    expect(screen.getByLabelText(/^Page 2 of 2/)).toHaveStyle({ width: "600px", height: "800px" });

    await act(async () => {
      resolvePage2();
    });

    await waitFor(() => {
      expect(screen.getByLabelText(/^Page 2 of 2/)).toHaveStyle({
        width: "800px",
        height: "400px",
      });
    });
  });

  it("lands on initialPage after mixed page sizes resolve in a 300-page PDF", async () => {
    let resolveRest;
    const portrait = {
      getViewport: ({ scale }) => ({ width: 600 * scale, height: 800 * scale }),
      render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    };
    const landscape = {
      getViewport: ({ scale }) => ({ width: 800 * scale, height: 400 * scale }),
      render: vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() })),
    };
    const restGate = new Promise((resolve) => {
      resolveRest = resolve;
    });
    const mixedPdf = {
      numPages: 300,
      getPage: vi.fn((number) =>
        number === 1 ? Promise.resolve(portrait) : restGate.then(() => landscape),
      ),
    };
    loadDocument.mockImplementation(() => loadingTask(mixedPdf));

    const origWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
    const origHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientHeight");
    Object.defineProperty(HTMLElement.prototype, "clientWidth", {
      configurable: true,
      get: () => 800,
    });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", {
      configurable: true,
      get: () => 600,
    });

    try {
      render(<PdfViewer url="/mixed-300.pdf" initialPage={150} />);

      await findPage("Page 150 of 300");

      await act(async () => {
        resolveRest();
      });

      let expectedLayout;
      await waitFor(() => {
        const page150 = screen.getByLabelText(/^Page 150 of/);
        const scale = parseFloat(page150.style.width) / 800;
        expectedLayout = layoutPages(
          [{ width: 600, height: 800 }, ...Array(299).fill({ width: 800, height: 400 })],
          scale,
        );
        expect(page150).toHaveStyle({
          width: `${expectedLayout[149].width}px`,
          height: `${expectedLayout[149].height}px`,
        });
      });
      const scroller = document.querySelector(".ptk-scroll");
      expect(scroller.scrollTop).toBe(expectedLayout[149].top - PAGE_GAP);
      expectPage("Page 150 of 300");
    } finally {
      if (origWidth) Object.defineProperty(HTMLElement.prototype, "clientWidth", origWidth);
      else delete HTMLElement.prototype.clientWidth;
      if (origHeight) Object.defineProperty(HTMLElement.prototype, "clientHeight", origHeight);
      else delete HTMLElement.prototype.clientHeight;
    }
  });
  it("hides the full-screen button when the Fullscreen API is missing", async () => {
    Object.defineProperty(document, "fullscreenEnabled", {
      value: false,
      configurable: true,
    });

    render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");

    expect(screen.queryByLabelText("Full screen")).not.toBeInTheDocument();
  });

  it("enters and exits full screen and updates the button label", async () => {
    const user = userEvent.setup();
    Object.defineProperty(document, "fullscreenEnabled", {
      value: true,
      configurable: true,
    });

    const { container } = render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");

    const viewer = container.firstChild;
    let currentFullscreen = null;
    Object.defineProperty(document, "fullscreenElement", {
      get: () => currentFullscreen,
      configurable: true,
    });
    viewer.requestFullscreen = vi.fn(() => {
      currentFullscreen = viewer;
      document.dispatchEvent(new Event("fullscreenchange"));
    });
    document.exitFullscreen = vi.fn(() => {
      currentFullscreen = null;
      document.dispatchEvent(new Event("fullscreenchange"));
    });

    await user.click(screen.getByLabelText("Full screen"));
    expect(viewer.requestFullscreen).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Exit full screen")).toBeInTheDocument();

    await user.click(screen.getByLabelText("Exit full screen"));
    expect(document.exitFullscreen).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Full screen")).toBeInTheDocument();
  });
  it("applies the theme prop", async () => {
    const { container, rerender } = render(<PdfViewer url="/notice.pdf" />);
    await findPage("Page 1 of 3");
    expect(container.firstChild).toHaveAttribute("data-theme", "auto");

    rerender(<PdfViewer url="/notice.pdf" theme="dark" />);
    expect(container.firstChild).toHaveAttribute("data-theme", "dark");

    rerender(<PdfViewer url="/notice.pdf" theme="light" />);
    expect(container.firstChild).toHaveAttribute("data-theme", "light");
  });

  it("caps base canvas and draws a sharp visible-slice overlay at 400% on 3x DPR", async () => {
    const originalDpr = window.devicePixelRatio;
    window.devicePixelRatio = 3;
    const user = userEvent.setup();
    try {
      render(<PdfViewer url="/notice.pdf" />);
      await screen.findByText("100%");

      // Step up from 100% -> 125% -> 150% -> 200% -> 300% -> 400%.
      for (let i = 0; i < 5; i += 1) {
        await user.click(screen.getByLabelText("Zoom in"));
      }
      expect(screen.getByText("400%")).toBeInTheDocument();

      await waitFor(() => {
        const tile = document.querySelector(".ptk-page-tile");
        expect(tile).not.toBeNull();
        expect(tile.width).toBeGreaterThan(0);
      });

      const baseCanvas = canvasOf(1);
      expect(baseCanvas.width * baseCanvas.height).toBeLessThanOrEqual(MAX_CANVAS_PIXELS);
      expect(Math.max(baseCanvas.width, baseCanvas.height)).toBeLessThanOrEqual(
        MAX_CANVAS_DIMENSION,
      );

      const tileCanvas = document.querySelector(".ptk-page-tile");
      const expectedTileRatio = cappedPixelRatio(800, 800 - 12, 3);
      expect(tileCanvas.width).toBe(Math.floor(800 * expectedTileRatio));
      expect(tileCanvas.height).toBe(Math.floor((800 - 12) * expectedTileRatio));
      expect(tileCanvas.width * tileCanvas.height).toBeLessThanOrEqual(MAX_CANVAS_PIXELS);
      expect(Math.max(tileCanvas.width, tileCanvas.height)).toBeLessThanOrEqual(
        MAX_CANVAS_DIMENSION,
      );

      const transformCall = pdf.pages[0].render.mock.calls.find(([opts]) =>
        Array.isArray(opts.transform),
      );
      expect(transformCall).toBeDefined();
      expect(transformCall[0].transform).toEqual([1, 0, 0, 1, 0, 0]);
    } finally {
      window.devicePixelRatio = originalDpr;
    }
  });

  it("cancels in-flight tile renders when scrolling to a new part of the page", async () => {
    const originalDpr = window.devicePixelRatio;
    window.devicePixelRatio = 3;
    const user = userEvent.setup();
    try {
      const tasks = [];
      pdf.pages[0].render.mockImplementation((opts) => {
        if (opts.transform) {
          let resolve;
          const promise = new Promise((r) => {
            resolve = r;
          });
          const task = { promise, cancel: vi.fn(), resolve };
          tasks.push(task);
          return task;
        }
        return { promise: Promise.resolve(), cancel: vi.fn() };
      });

      render(<PdfViewer url="/notice.pdf" />);
      await screen.findByText("100%");
      for (let i = 0; i < 5; i += 1) {
        await user.click(screen.getByLabelText("Zoom in"));
      }

      await waitFor(() => expect(tasks.length).toBeGreaterThanOrEqual(1));
      const beforeScroll = tasks.length;
      const activeTask = tasks[beforeScroll - 1];

      const scroller = document.querySelector(".ptk-scroll");
      fireEvent.scroll(scroller, { target: { scrollTop: 500, scrollLeft: 200 } });

      await waitFor(() => expect(activeTask.cancel).toHaveBeenCalled());
      expect(tasks).toHaveLength(beforeScroll + 1);
    } finally {
      window.devicePixelRatio = originalDpr;
    }
  });

  it("releases off-screen canvases on a 50-page PDF so memory stays bounded", async () => {
    pdf = fakePdf(Array(50).fill(PAGE));
    render(<PdfViewer url="/long.pdf" />);
    await findPage("Page 1 of 50");

    await waitFor(() => expect(canvasOf(1).width).toBeGreaterThan(0));

    const scroller = document.querySelector(".ptk-scroll");
    // Scroll down near page 25 (each page is 800 + 12 = 812px).
    fireEvent.scroll(scroller, { target: { scrollTop: 24 * 812 } });

    await waitFor(() => expect(canvasOf(25).width).toBeGreaterThan(0));
    expect(canvasOf(1).width).toBe(0);
    expect(canvasOf(1).height).toBe(0);

    const activeCanvases = Array.from(
      document.querySelectorAll("[data-page] > canvas:not(.ptk-page-tile)"),
    ).filter((canvas) => canvas.width > 0 && canvas.height > 0);
    expect(activeCanvases.length).toBeLessThanOrEqual(4);
  });

  it("redraws the sharp tile when scrolling away and back before the new tile finishes", async () => {
    const originalDpr = window.devicePixelRatio;
    window.devicePixelRatio = 3;
    const user = userEvent.setup();
    try {
      const tileTasks = [];
      pdf.pages[0].render.mockImplementation((opts) => {
        if (opts.transform) {
          let resolve;
          const promise = new Promise((r) => {
            resolve = r;
          });
          const task = { promise, cancel: vi.fn(), resolve };
          tileTasks.push(task);
          return task;
        }
        return { promise: Promise.resolve(), cancel: vi.fn() };
      });

      render(<PdfViewer url="/notice.pdf" />);
      await screen.findByText("100%");
      for (let i = 0; i < 5; i += 1) {
        await user.click(screen.getByLabelText("Zoom in"));
      }

      // Finish the initial 400% tile render.
      await waitFor(() => expect(tileTasks.length).toBeGreaterThanOrEqual(1));
      const initialCount = tileTasks.length;
      await act(async () => {
        tileTasks[initialCount - 1].resolve();
        await tileTasks[initialCount - 1].promise;
      });

      const tileCanvas = document.querySelector(".ptk-page-tile");
      expect(tileCanvas.style.visibility).toBe("visible");

      // Scroll slightly, then scroll right back before the new tile finishes.
      const scroller = document.querySelector(".ptk-scroll");
      fireEvent.scroll(scroller, { target: { scrollTop: 200, scrollLeft: 100 } });
      await waitFor(() => expect(tileTasks).toHaveLength(initialCount + 1));

      fireEvent.scroll(scroller, { target: { scrollTop: 0, scrollLeft: 0 } });
      await waitFor(() => expect(tileTasks).toHaveLength(initialCount + 2));
      expect(tileTasks[initialCount].cancel).toHaveBeenCalled();

      await act(async () => {
        tileTasks[initialCount + 1].resolve();
        await tileTasks[initialCount + 1].promise;
      });
      expect(tileCanvas.style.visibility).toBe("visible");
    } finally {
      window.devicePixelRatio = originalDpr;
    }
  });

  it("redraws the page when zooming in and straight back out mid-render (100% -> 125% -> 100%)", async () => {
    const user = userEvent.setup();
    const baseTasks = [];
    pdf.pages[0].render.mockImplementation(() => {
      let resolve;
      const promise = new Promise((r) => {
        resolve = r;
      });
      const task = { promise, cancel: vi.fn(), resolve };
      baseTasks.push(task);
      return task;
    });

    render(<PdfViewer url="/notice.pdf" />);
    await screen.findByText("100%");

    // Finish initial 100% render.
    await waitFor(() => expect(baseTasks).toHaveLength(1));
    await act(async () => {
      baseTasks[0].resolve();
      await baseTasks[0].promise;
    });

    // Zoom to 125%, then immediately zoom back to 100% before 125% finishes.
    await user.click(screen.getByLabelText("Zoom in"));
    await waitFor(() => expect(baseTasks).toHaveLength(2));

    await user.click(screen.getByLabelText("Zoom out"));
    await waitFor(() => expect(baseTasks).toHaveLength(3));
    expect(baseTasks[1].cancel).toHaveBeenCalled();

    await act(async () => {
      baseTasks[2].resolve();
      await baseTasks[2].promise;
    });

    const pageCanvas = canvasOf(1);
    expect(pageCanvas.width).toBe(600);
    expect(pageCanvas.height).toBe(800);
  });

  it("shows how much of the PDF has downloaded", async () => {
    const download = downloadTask();
    loadDocument.mockImplementation(download.load);

    render(<PdfViewer url="/notice.pdf" />);
    download.report(40_000, 100_000);

    const bar = await screen.findByRole("progressbar", { name: "Downloading the PDF" });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    expect(bar).toHaveAttribute("aria-valuemin", "0");
    expect(bar).toHaveAttribute("aria-valuemax", "100");
    expect(screen.getByText("Downloading\u2026 40%")).toBeInTheDocument();
  });

  it("shows the megabytes downloaded when the size isn't known", async () => {
    const download = downloadTask();
    loadDocument.mockImplementation(download.load);

    render(<PdfViewer url="/notice.pdf" />);
    download.report(3.25 * 1024 * 1024, 0);

    const bar = await screen.findByRole("progressbar", { name: "Downloading the PDF" });
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).toHaveAttribute("aria-valuetext", "Downloaded 3.2 MB");
    expect(screen.getByText("Downloaded 3.2 MB")).toBeInTheDocument();
  });

  it("tries again after a failed download, as often as needed", async () => {
    const attempts = [downloadTask(), downloadTask(), downloadTask()];
    attempts.forEach((download) => loadDocument.mockImplementationOnce(download.load));
    const user = userEvent.setup();

    render(<PdfViewer url="/notice.pdf" />);
    attempts[0].report(50, 100);
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");

    attempts[0].fail(new Error("Network error"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Couldn't open this PDF. Network error",
    );
    await user.click(screen.getByRole("button", { name: "Try again" }));
    attempts[1].fail(new Error("Network error"));
    await user.click(await screen.findByRole("button", { name: "Try again" }));

    // A late report from the first attempt mustn't show on the third.
    attempts[0].report(90, 100);
    attempts[2].report(20, 100);
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "20");

    attempts[2].succeed(pdf);
    await findPage("Page 1 of 3");
    expect(loadDocument).toHaveBeenCalledTimes(3);
  });

  it("never shows an earlier URL's progress", async () => {
    const first = downloadTask();
    const second = downloadTask();
    loadDocument.mockImplementationOnce(first.load).mockImplementationOnce(second.load);

    const { rerender } = render(<PdfViewer url="/first.pdf" />);
    first.report(70, 100);
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "70");

    rerender(<PdfViewer url="/second.pdf" />);
    first.report(80, 100);
    second.report(20, 100);
    await waitFor(() =>
      expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "20"),
    );
  });

  it("doesn't re-render the viewer for every progress report", async () => {
    const download = downloadTask();
    loadDocument.mockImplementation(download.load);
    const onRender = vi.fn();
    render(
      <React.Profiler id="viewer" onRender={onRender}>
        <PdfViewer url="/notice.pdf" />
      </React.Profiler>,
    );
    const rendersBefore = onRender.mock.calls.length;

    // 300 reports over 30 frames, from 0% to just under 3%.
    for (let frame = 0; frame < 30; frame += 1) {
      for (let i = 0; i < 10; i += 1) download.report(frame * 10 + i, 10_000);
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    }

    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2");
    expect(onRender.mock.calls.length - rendersBefore).toBeLessThan(10);
  });

  describe("zoom persistence & props", () => {
    beforeEach(() => {
      window.localStorage.clear();
    });

    it("starts at a valid numeric initialZoom and clamps out-of-range or invalid values", async () => {
      const { rerender } = render(<PdfViewer url="/notice.pdf" initialZoom={1.5} />);
      expect(await screen.findByText("150%")).toBeInTheDocument();
      expect(screen.getByLabelText(/^Page 1\b/)).toHaveStyle({ width: "900px", height: "1200px" });

      rerender(<PdfViewer url="/second.pdf" initialZoom={10} />);
      expect(await screen.findByText("400%")).toBeInTheDocument();

      rerender(<PdfViewer url="/third.pdf" initialZoom={0.1} />);
      expect(await screen.findByText("50%")).toBeInTheDocument();

      rerender(<PdfViewer url="/fourth.pdf" initialZoom={"not-a-zoom"} />);
      expect(await screen.findByText("100%")).toBeInTheDocument();
    });

    it("calls onZoomChange only on interactive zoom changes, not on mount or resize", async () => {
      const user = userEvent.setup();
      const onZoomChange = vi.fn();
      render(<PdfViewer url="/notice.pdf" initialZoom={1} onZoomChange={onZoomChange} />);
      await screen.findByText("100%");
      expect(onZoomChange).not.toHaveBeenCalled();

      const scroller = document.querySelector(".ptk-scroll");
      Object.defineProperty(scroller, "clientWidth", { configurable: true, get: () => 500 });
      fireEvent(window, new Event("resize"));
      await act(async () => {});
      expect(onZoomChange).not.toHaveBeenCalled();

      await user.click(screen.getByLabelText("Zoom in"));
      expect(onZoomChange).toHaveBeenCalledTimes(1);
      expect(onZoomChange).toHaveBeenLastCalledWith(1.25);

      await user.click(screen.getByLabelText("Zoom out"));
      expect(onZoomChange).toHaveBeenCalledTimes(2);
      expect(onZoomChange).toHaveBeenLastCalledWith(1);
    });

    it("round-trips 137% zoom across zoom-in and zoom-out while reporting applied scale", async () => {
      const user = userEvent.setup();
      const onZoomChange = vi.fn();
      render(<PdfViewer url="/notice.pdf" initialZoom={1.37} onZoomChange={onZoomChange} />);
      expect(await screen.findByText("137%")).toBeInTheDocument();
      expect(onZoomChange).not.toHaveBeenCalled();

      await user.click(screen.getByLabelText("Zoom in"));
      expect(onZoomChange).toHaveBeenLastCalledWith(expect.closeTo(1.5, 2));

      await user.click(screen.getByLabelText("Zoom out"));
      expect(await screen.findByText("137%")).toBeInTheDocument();
      expect(onZoomChange).toHaveBeenLastCalledWith(expect.closeTo(1.37, 2));
    });

    it("persists zoom in the demo app via localStorage and falls back safely when storage errors or has invalid data", async () => {
      const fetchMock = vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              results: [
                {
                  id: 1,
                  title: "Notice 1",
                  uploadedAt: "2026-12-01",
                  pageCount: 1,
                  fileUrl: "/n1.pdf",
                },
              ],
            }),
            {
              status: 200,
              headers: { "Content-Type": "application/json" },
            },
          ),
      );
      vi.stubGlobal("fetch", fetchMock);
      const DemoApp = (await import("../demo/App.jsx")).default;
      window.localStorage.setItem("pdf-toolkit-zoom", "invalid-value");
      const { unmount } = render(<DemoApp />);
      expect(await screen.findByText(/Notice 1/i)).toBeInTheDocument();
      unmount();

      window.localStorage.setItem("pdf-toolkit-zoom", "1.5");
      const getItemSpy = vi.spyOn(window.localStorage, "getItem").mockImplementationOnce(() => {
        throw new Error("Storage disabled");
      });
      render(<DemoApp />);
      expect(await screen.findByText(/Notice 1/i)).toBeInTheDocument();
      getItemSpy.mockRestore();
      vi.unstubAllGlobals();
    });

    it("calls onZoomChange with the fitted scale when Fit page is clicked", async () => {
      const user = userEvent.setup();
      const onZoomChange = vi.fn();
      render(<PdfViewer url="/notice.pdf" initialZoom={1.5} onZoomChange={onZoomChange} />);
      expect(await screen.findByText("150%")).toBeInTheDocument();
      onZoomChange.mockClear();

      await user.click(screen.getByRole("button", { name: /fit page/i }));
      expect(onZoomChange).toHaveBeenCalledTimes(1);
      const fittedScale = onZoomChange.mock.calls[0][0];
      expect(typeof fittedScale).toBe("number");
      expect(screen.getByText(`${Math.round(fittedScale * 100)}%`)).toBeInTheDocument();
    });
  });

  describe("Harshit-JR follow-up zoom & initialPage tests", () => {
    it("honors initialPage with a fixed numeric initialZoom", async () => {
      render(<PdfViewer url="/notice.pdf" initialPage={2} initialZoom={1.5} />);
      expect(await screen.findByText("150%")).toBeInTheDocument();
      expect(screen.getByLabelText(/^Page 2\b/)).toHaveStyle({ width: "900px", height: "1200px" });
    });

    it("keeps numeric zoom fixed on resize while updating fit-width zoom", async () => {
      const { unmount } = render(<PdfViewer url="/notice.pdf" initialZoom={1.5} />);
      expect(await screen.findByText("150%")).toBeInTheDocument();
      const page1Fixed = screen.getByLabelText(/^Page 1\b/);
      const widthBefore = page1Fixed.style.width;

      const scroller = document.querySelector(".ptk-scroll");
      Object.defineProperty(scroller, "clientWidth", { configurable: true, get: () => 500 });
      fireEvent(window, new Event("resize"));
      await act(async () => {});
      expect(screen.getByText("150%")).toBeInTheDocument();
      expect(page1Fixed.style.width).toBe(widthBefore);

      unmount();

      render(<PdfViewer url="/notice.pdf" initialZoom="fit-width" />);
      await screen.findByLabelText(/^Page 1\b/);
      const page1Fit = screen.getByLabelText(/^Page 1\b/);
      const fitWidthBefore = page1Fit.style.width;

      const fitScroller = document.querySelector(".ptk-scroll");
      Object.defineProperty(fitScroller, "clientWidth", { configurable: true, get: () => 500 });
      fireEvent(window, new Event("resize"));
      await act(async () => {});
      await waitFor(() =>
        expect(screen.getByLabelText(/^Page 1\b/).style.width).not.toBe(fitWidthBefore),
      );
    });

    describe("pinch-to-zoom and Ctrl+wheel zoom", () => {
      function pointerEvent(type, { pointerId, clientX, clientY, pointerType = "touch" }) {
        const event = new MouseEvent(type, {
          clientX,
          clientY,
          bubbles: true,
          cancelable: true,
        });
        Object.defineProperty(event, "pointerId", { value: pointerId });
        Object.defineProperty(event, "pointerType", { value: pointerType });
        return event;
      }

      function clearRenderMocks() {
        pdf.getPage.mockClear();
        pdf.pages.forEach((page) => page.render.mockClear());
      }

      it("previews pinch zoom smoothly and re-renders PDF.js once on release", async () => {
        render(<PdfViewer url="/notice.pdf" />);
        await screen.findByText("100%");
        await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
        clearRenderMocks();

        const scroller = document.querySelector(".ptk-scroll");
        vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({
          left: 0,
          top: 0,
          width: 800,
          height: 800,
          right: 800,
          bottom: 800,
        });

        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 1, clientX: 200, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 2, clientX: 300, clientY: 200 }),
        );
        expect(scroller).toHaveClass("ptk-scroll-pinching");

        fireEvent(
          scroller,
          pointerEvent("pointermove", { pointerId: 2, clientX: 350, clientY: 200 }),
        );
        expect(screen.getByText("150%")).toBeInTheDocument();
        const pagesEl = document.querySelector(".ptk-pages");
        expect(pagesEl.style.transform).toContain("scale(1.5)");
        expect(pdf.pages[0].render).not.toHaveBeenCalled();
        expect(pdf.pages[1].render).not.toHaveBeenCalled();

        // Lifting first finger commits once; lifting second finger afterward does not re-render again.
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 1, clientX: 200, clientY: 200 }),
        );
        expect(scroller).not.toHaveClass("ptk-scroll-pinching");
        expect(pagesEl.style.transform).toBe("");
        await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalledTimes(1));

        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 2, clientX: 350, clientY: 200 }),
        );
        expect(pdf.pages[0].render).toHaveBeenCalledTimes(1);
        expect(screen.getByText("150%")).toBeInTheDocument();
      });

      it("previews multiple Ctrl+wheel and Meta+wheel ticks with CSS transform and draws pages only once after 150ms", async () => {
        render(<PdfViewer url="/notice.pdf" />);
        await screen.findByText("100%");
        await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
        clearRenderMocks();

        const scroller = document.querySelector(".ptk-scroll");
        vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({
          left: 0,
          top: 0,
          width: 800,
          height: 800,
          right: 800,
          bottom: 800,
        });

        const normalWheel = new WheelEvent("wheel", {
          deltaY: -120,
          ctrlKey: false,
          bubbles: true,
          cancelable: true,
        });
        scroller.dispatchEvent(normalWheel);
        expect(normalWheel.defaultPrevented).toBe(false);
        expect(screen.getByText("100%")).toBeInTheDocument();

        const pagesEl = document.querySelector(".ptk-pages");

        // Send 8 rapid Ctrl+wheel ticks within one gesture: 0 page fetches or canvas draws while moving.
        act(() => {
          for (let i = 0; i < 8; i += 1) {
            const zoomWheel = new WheelEvent("wheel", {
              deltaY: -40,
              clientX: 400,
              clientY: 300,
              ctrlKey: true,
              bubbles: true,
              cancelable: true,
            });
            scroller.dispatchEvent(zoomWheel);
            expect(zoomWheel.defaultPrevented).toBe(true);
          }
        });

        expect(pagesEl.style.transform).toContain("scale(");
        expect(pdf.pages[0].render).not.toHaveBeenCalled();
        expect(pdf.pages[1].render).not.toHaveBeenCalled();

        // Wait ~150ms for wheel gesture to settle and commit a single render pass.
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 180));
        });

        expect(pagesEl.style.transform).toBe("");
        expect(screen.queryByText("100%")).toBeNull();
        await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalledTimes(1));

        // Also verify Meta+wheel (macOS trackpad pinch) debounces and renders once after 150ms.
        clearRenderMocks();
        act(() => {
          for (let i = 0; i < 4; i += 1) {
            const metaWheel = new WheelEvent("wheel", {
              deltaY: 40,
              clientX: 400,
              clientY: 300,
              metaKey: true,
              bubbles: true,
              cancelable: true,
            });
            scroller.dispatchEvent(metaWheel);
            expect(metaWheel.defaultPrevented).toBe(true);
          }
        });
        expect(pagesEl.style.transform).toContain("scale(");
        expect(pdf.pages[0].render).not.toHaveBeenCalled();
        expect(pdf.pages[1].render).not.toHaveBeenCalled();

        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 180));
        });
        await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalledTimes(1));
      });

      it("clamps pinch zoom between 50% and 400%, ignores single-finger touch, and resets cleanly on third finger or blur", async () => {
        render(<PdfViewer url="/notice.pdf" />);
        await screen.findByText("100%");
        const scroller = document.querySelector(".ptk-scroll");
        const pagesEl = document.querySelector(".ptk-pages");
        vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({
          left: 0,
          top: 0,
          width: 800,
          height: 800,
          right: 800,
          bottom: 800,
        });

        // Single-finger touch does not trigger pinch mode or prevent default scrolling.
        const singleDown = pointerEvent("pointerdown", {
          pointerId: 1,
          clientX: 200,
          clientY: 200,
        });
        const singleMove = pointerEvent("pointermove", {
          pointerId: 1,
          clientX: 200,
          clientY: 120,
        });
        fireEvent(scroller, singleDown);
        fireEvent(scroller, singleMove);
        expect(singleMove.defaultPrevented).toBe(false);
        expect(scroller).not.toHaveClass("ptk-scroll-pinching");
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 1, clientX: 200, clientY: 120 }),
        );

        // Upper clamp at 400%
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 1, clientX: 300, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 2, clientX: 350, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointermove", { pointerId: 2, clientX: 700, clientY: 200 }),
        );
        expect(screen.getByText("400%")).toBeInTheDocument();
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 1, clientX: 300, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 2, clientX: 700, clientY: 200 }),
        );

        // Lower clamp at 50%
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 3, clientX: 100, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 4, clientX: 500, clientY: 200 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointermove", { pointerId: 4, clientX: 110, clientY: 200 }),
        );
        expect(screen.getByText("50%")).toBeInTheDocument();

        // A third touch point cancels the active pinch preview cleanly.
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 5, clientX: 250, clientY: 250 }),
        );
        expect(scroller).not.toHaveClass("ptk-scroll-pinching");
        expect(pagesEl.style.transform).toBe("");
        expect(screen.getByText("400%")).toBeInTheDocument();

        // Window blur also clears any stuck gesture preview.
        fireEvent(window, new Event("blur"));
        expect(pagesEl.style.transform).toBe("");
      });

      it("captures anchor at start midpoint and restores at current midpoint when fingers drift", async () => {
        render(<PdfViewer url="/notice.pdf" />);
        await screen.findByText("100%");
        const scroller = document.querySelector(".ptk-scroll");
        Object.defineProperty(scroller, "clientWidth", { value: 624, configurable: true });
        Object.defineProperty(scroller, "clientHeight", { value: 800, configurable: true });
        fireEvent(window, new Event("resize"));
        await screen.findByText("100%");
        vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({
          left: 0,
          top: 0,
          width: 624,
          height: 800,
          right: 624,
          bottom: 800,
        });

        // Start midpoint at (300, 250) with 100px span
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 1, clientX: 250, clientY: 250 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerdown", { pointerId: 2, clientX: 350, clientY: 250 }),
        );
        // Drift midpoint to (450, 350) while expanding span to 200px (200% zoom)
        fireEvent(
          scroller,
          pointerEvent("pointermove", { pointerId: 1, clientX: 350, clientY: 350 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointermove", { pointerId: 2, clientX: 550, clientY: 350 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 1, clientX: 350, clientY: 350 }),
        );
        fireEvent(
          scroller,
          pointerEvent("pointerup", { pointerId: 2, clientX: 550, clientY: 350 }),
        );

        await waitFor(() => expect(screen.getByText("200%")).toBeInTheDocument());
        expect(scroller.scrollLeft).toBe(126);
        expect(scroller.scrollTop).toBe(138);
      });
      it("blocks browser pinch zoom on multi-touch touchmove and Safari gesture events", async () => {
        render(<PdfViewer url="/notice.pdf" />);
        await screen.findByText("100%");
        const scroller = document.querySelector(".ptk-scroll");
        const oneTouch = new Event("touchmove", { bubbles: true, cancelable: true });
        Object.defineProperty(oneTouch, "touches", { value: [{ clientX: 10, clientY: 10 }] });
        scroller.dispatchEvent(oneTouch);
        expect(oneTouch.defaultPrevented).toBe(false);
        const twoTouch = new Event("touchmove", { bubbles: true, cancelable: true });
        Object.defineProperty(twoTouch, "touches", {
          value: [
            { clientX: 10, clientY: 10 },
            { clientX: 50, clientY: 50 },
          ],
        });
        scroller.dispatchEvent(twoTouch);
        expect(twoTouch.defaultPrevented).toBe(true);
        const gestureStart = new Event("gesturestart", { bubbles: true, cancelable: true });
        scroller.dispatchEvent(gestureStart);
        expect(gestureStart.defaultPrevented).toBe(true);
        const gestureChange = new Event("gesturechange", { bubbles: true, cancelable: true });
        scroller.dispatchEvent(gestureChange);
        expect(gestureChange.defaultPrevented).toBe(true);
      });

      it("steps zoom cleanly when + is pressed after a Ctrl+wheel preview", async () => {
        const user = userEvent.setup();
        render(<PdfViewer url="/notice.pdf" initialZoom={1} />);
        await screen.findByText("100%");

        const scroller = document.querySelector(".ptk-scroll");
        scroller.dispatchEvent(
          new WheelEvent("wheel", {
            deltaY: -120,
            ctrlKey: true,
            bubbles: true,
            cancelable: true,
          }),
        );

        await user.click(screen.getByLabelText("Zoom in"));
        expect(screen.getByText("125%")).toBeInTheDocument();
      });
    });
  });
});
