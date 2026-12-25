import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { beforeEach, expect, it, vi } from "vitest";

import PdfThumbnail from "../src/PdfThumbnail.jsx";
import { loadDocument } from "../src/pdfjs.js";
import { fakePdf, loadingTask } from "./fakePdf.js";

vi.mock("../src/pdfjs.js", () => ({ loadDocument: vi.fn() }));

beforeEach(() => {
  loadDocument.mockReset();
});

it("draws the first page at the given width", async () => {
  const pdf = fakePdf([{ width: 595, height: 842 }]);
  loadDocument.mockImplementation(() => loadingTask(pdf));

  render(<PdfThumbnail url="/notice.pdf" width={100} />);

  expect(await screen.findByLabelText("Page 1")).toHaveStyle({ width: "100px", height: "141px" });
  // The canvas shows up before the page is drawn on it, so wait for the draw.
  await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
});

it("shows a placeholder when the PDF can't be opened", async () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  loadDocument.mockImplementation(() => loadingTask(new Error("Missing PDF")));

  render(<PdfThumbnail url="/missing.pdf" />);

  expect(await screen.findByText("PDF")).toBeInTheDocument();
  expect(consoleError).not.toHaveBeenCalled();
  consoleError.mockRestore();
});

it("explains what to do when the PDF.js worker isn't configured", async () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  const workerError = new Error('No "GlobalWorkerOptions.workerSrc" specified.');
  loadDocument.mockImplementation(() => loadingTask(workerError));

  render(<PdfThumbnail url="/notice.pdf" />);

  const errorLabel = await screen.findByText("No worker");
  expect(errorLabel).not.toHaveAttribute("role");
  expect(errorLabel).toHaveAttribute(
    "title",
    "PDF.js worker is not configured. Call setWorkerSrc() before rendering (see the README).",
  );
  expect(consoleError).toHaveBeenCalledWith(
    "PDF.js worker is not configured. Call setWorkerSrc() before rendering (see the README).",
    workerError,
  );
  consoleError.mockRestore();
});

it("keeps showing the loading placeholder until the page is drawn", async () => {
  let finishRender;
  const pdf = fakePdf([{ width: 595, height: 842 }]);
  pdf.pages[0].render.mockImplementation(() => ({
    promise: new Promise((resolve) => {
      finishRender = resolve;
    }),
    cancel: vi.fn(),
  }));
  loadDocument.mockImplementation(() => loadingTask(pdf));

  const { container } = render(<PdfThumbnail url="/notice.pdf" width={100} />);

  expect(container.querySelector(".ptk-thumbnail-placeholder")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "Page 1" })).toBeInTheDocument();

  await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
  expect(container.querySelector(".ptk-thumbnail-placeholder")).toBeInTheDocument();

  finishRender();

  await waitFor(() =>
    expect(container.querySelector(".ptk-thumbnail-placeholder")).not.toBeInTheDocument(),
  );
  expect(screen.getByRole("img", { name: "Page 1" })).toBeInTheDocument();
});

it("shows the fallback when reading the page fails", async () => {
  const pdf = fakePdf([{ width: 595, height: 842 }]);
  pdf.getPage.mockRejectedValue(new Error("Corrupt page"));
  loadDocument.mockImplementation(() => loadingTask(pdf));

  render(<PdfThumbnail url="/corrupt.pdf" />);

  expect(await screen.findByText("PDF")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "Page 1" })).toBeInTheDocument();
});

it("shows the fallback when drawing the page fails", async () => {
  const pdf = fakePdf([{ width: 595, height: 842 }]);
  pdf.pages[0].render.mockImplementation(() => ({
    promise: Promise.reject(new Error("Render failed")),
    cancel: vi.fn(),
  }));
  loadDocument.mockImplementation(() => loadingTask(pdf));

  render(<PdfThumbnail url="/bad-draw.pdf" />);

  expect(await screen.findByText("PDF")).toBeInTheDocument();
  expect(screen.queryByText("This page couldn't be shown.")).not.toBeInTheDocument();
  expect(screen.getByRole("img", { name: "Page 1" })).toBeInTheDocument();
});

it("resets and loads a new PDF when url changes after a failure", async () => {
  loadDocument.mockImplementation(() => loadingTask(new Error("Missing PDF")));

  const { container, rerender } = render(<PdfThumbnail url="/missing.pdf" />);
  expect(await screen.findByText("PDF")).toBeInTheDocument();

  const pdf = fakePdf([{ width: 595, height: 842 }]);
  loadDocument.mockImplementation(() => loadingTask(pdf));

  rerender(<PdfThumbnail url="/good.pdf" />);

  expect(screen.queryByText("PDF")).not.toBeInTheDocument();
  expect(container.querySelector(".ptk-thumbnail-placeholder")).toBeInTheDocument();

  await waitFor(() =>
    expect(container.querySelector(".ptk-thumbnail-placeholder")).not.toBeInTheDocument(),
  );
  expect(pdf.pages[0].render).toHaveBeenCalled();
});

it("shows another page if asked", async () => {
  const pdf = fakePdf([
    { width: 595, height: 842 },
    { width: 842, height: 595 },
  ]);
  loadDocument.mockImplementation(() => loadingTask(pdf));

  render(<PdfThumbnail url="/notice.pdf" page={2} width={100} />);

  await waitFor(() => expect(screen.getByLabelText("Page 2")).toHaveStyle({ height: "70px" }));
});

it("shows a server thumbnail without requesting the PDF", () => {
  const { container } = render(
    <PdfThumbnail url="/notice.pdf" thumbnailUrl="/notice.jpg" width={100} />,
  );

  expect(container.querySelector("img")).toHaveAttribute("src", "/notice.jpg");
  expect(loadDocument).not.toHaveBeenCalled();
});

it("sizes the thumbnail box to a landscape server image", () => {
  const { container } = render(
    <PdfThumbnail url="/notice.pdf" thumbnailUrl="/notice.jpg" width={100} />,
  );
  const image = container.querySelector("img");
  Object.defineProperty(image, "naturalWidth", { configurable: true, value: 240 });
  Object.defineProperty(image, "naturalHeight", { configurable: true, value: 170 });

  fireEvent.load(image);

  expect(container.querySelector(".ptk-thumbnail")).toHaveStyle({ height: "71px" });
});

it("falls back to the PDF if the server thumbnail fails", async () => {
  const pdf = fakePdf([{ width: 595, height: 842 }]);
  loadDocument.mockImplementation(() => loadingTask(pdf));
  const { container } = render(
    <PdfThumbnail url="/notice.pdf" thumbnailUrl="/missing.jpg" width={100} />,
  );

  fireEvent.error(container.querySelector("img"));

  expect(await screen.findByLabelText("Page 1")).toBeInTheDocument();
  expect(loadDocument).toHaveBeenCalledWith("/notice.pdf", expect.anything());
  await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());
});

it("shows a placeholder when the PDF can't be opened", async () => {
  loadDocument.mockImplementation(() => loadingTask(new Error("Missing PDF")));

  render(<PdfThumbnail url="/missing.pdf" />);

  expect(await screen.findByText("PDF")).toBeInTheDocument();
});

it("uses a custom label when provided", () => {
  loadDocument.mockImplementation(() => loadingTask(fakePdf([{ width: 595, height: 842 }])));
  render(<PdfThumbnail url="/notice.pdf" label="First page of the hostel fee notice" />);

  expect(
    screen.getByRole("img", { name: "First page of the hostel fee notice" }),
  ).toBeInTheDocument();
});

it("hides decorative thumbnails from screen readers", () => {
  loadDocument.mockImplementation(() => loadingTask(fakePdf([{ width: 595, height: 842 }])));
  const { container } = render(<PdfThumbnail url="/notice.pdf" decorative />);
  const thumbnail = container.querySelector(".ptk-thumbnail");

  expect(thumbnail).toHaveAttribute("aria-hidden", "true");
  expect(thumbnail).not.toHaveAttribute("role");
  expect(thumbnail).not.toHaveAttribute("aria-label");
  expect(screen.queryByRole("img")).toBeNull();
});
it.each([false, true])("does not load links in thumbnails (decorative=%s)", async (decorative) => {
  const pdf = fakePdf([
    {
      width: 595,
      height: 842,
      annotations: [
        {
          id: "website",
          subtype: "Link",
          rect: [10, 700, 110, 720],
          url: "https://example.com/",
        },
        {
          id: "internal",
          subtype: "Link",
          rect: [10, 650, 110, 670],
          dest: [0, { name: "Fit" }],
        },
      ],
    },
  ]);

  loadDocument.mockImplementation(() => loadingTask(pdf));

  const { container } = render(
    <button type="button">
      <PdfThumbnail url="/notice.pdf" width={100} decorative={decorative} />
    </button>,
  );

  await waitFor(() => expect(pdf.pages[0].render).toHaveBeenCalled());

  expect(pdf.pages[0].getAnnotations).not.toHaveBeenCalled();
  expect(container.querySelector("a")).toBeNull();
  expect(container.querySelector(".ptk-link-layer")).toBeNull();
});
