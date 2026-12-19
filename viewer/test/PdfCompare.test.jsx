import React from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { downloadTask, fakePdf, loadingTask } from "./fakePdf.js";

const loadDocumentMock = vi.fn();

vi.mock("../src/pdfjs.js", () => ({
  loadDocument: (...args) => loadDocumentMock(...args),
}));

const { default: PdfCompare } = await import("../src/PdfCompare.jsx");

const PAGE = { width: 600, height: 800, text: "Hostel fee due 20 December" };
const UPDATED_PAGE = { width: 600, height: 800, text: "Hostel fee due 24 December" };

describe("PdfCompare", () => {
  beforeEach(() => {
    loadDocumentMock.mockReset();
  });

  it("loads each PDF only once and destroys both tasks on unmount", async () => {
    const oldTask = loadingTask(fakePdf([PAGE]));
    const newTask = loadingTask(fakePdf([UPDATED_PAGE]));

    loadDocumentMock.mockImplementation((url) => {
      if (url === "/old.pdf") return oldTask;
      if (url === "/new.pdf") return newTask;
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { unmount } = render(<PdfCompare oldUrl="/old.pdf" newUrl="/new.pdf" />);

    await waitFor(() => {
      expect(screen.getByText(/Change 1 of 1/i)).toBeInTheDocument();
    });

    expect(loadDocumentMock).toHaveBeenCalledTimes(2);
    expect(loadDocumentMock.mock.calls.map((c) => c[0])).toEqual(["/old.pdf", "/new.pdf"]);
    expect(oldTask.destroy).not.toHaveBeenCalled();
    expect(newTask.destroy).not.toHaveBeenCalled();

    unmount();

    expect(oldTask.destroy).toHaveBeenCalledTimes(1);
    expect(newTask.destroy).toHaveBeenCalledTimes(1);
  });

  it("destroys previous tasks when switching pairs and loads the new pair once each", async () => {
    const oldA = loadingTask(fakePdf([PAGE]));
    const newA = loadingTask(fakePdf([UPDATED_PAGE]));
    const oldB = downloadTask();
    const newB = downloadTask();

    loadDocumentMock.mockImplementation((url, options) => {
      if (url === "/old-a.pdf") return oldA;
      if (url === "/new-a.pdf") return newA;
      if (url === "/old-b.pdf") return oldB.load(url, options);
      if (url === "/new-b.pdf") return newB.load(url, options);
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { rerender } = render(<PdfCompare oldUrl="/old-a.pdf" newUrl="/new-a.pdf" />);

    await waitFor(() => {
      expect(screen.getByText(/Change 1 of 1/i)).toBeInTheDocument();
    });

    rerender(<PdfCompare oldUrl="/old-b.pdf" newUrl="/new-b.pdf" />);

    expect(oldA.destroy).toHaveBeenCalledTimes(1);
    expect(newA.destroy).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Change 1 of 1/i)).not.toBeInTheDocument();
    expect(loadDocumentMock).toHaveBeenCalledTimes(4);

    await act(async () => {
      oldB.succeed(fakePdf([PAGE]));
      newB.succeed(fakePdf([PAGE]));
    });

    await waitFor(() => {
      expect(screen.getByText(/No text changes found/i)).toBeInTheDocument();
    });
    expect(oldB.destroy).not.toHaveBeenCalled();
    expect(newB.destroy).not.toHaveBeenCalled();
  });

  it("shows download progress and lets the user retry a failed download", async () => {
    const user = userEvent.setup();
    const oldDownload = downloadTask();
    const newDownload = downloadTask();
    let oldAttempts = 0;

    loadDocumentMock.mockImplementation((url, options) => {
      if (url === "/old.pdf") {
        oldAttempts += 1;
        if (oldAttempts === 1) return oldDownload.load(url, options);
        return loadingTask(fakePdf([PAGE]));
      }
      if (url === "/new.pdf") return newDownload.load(url, options);
      throw new Error(`Unexpected URL: ${url}`);
    });

    render(<PdfCompare oldUrl="/old.pdf" newUrl="/new.pdf" />);

    act(() => {
      oldDownload.report(50, 100);
    });

    await waitFor(() => {
      expect(screen.getByRole("progressbar", { name: /Downloading the PDF/i })).toHaveAttribute(
        "aria-valuenow",
        "50",
      );
    });

    await act(async () => {
      oldDownload.fail(new Error("Network error"));
      newDownload.succeed(fakePdf([UPDATED_PAGE]));
    });

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Try again/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Try again/i }));

    await waitFor(() => {
      expect(screen.getByText(/Change 1 of 1/i)).toBeInTheDocument();
    });
    expect(oldAttempts).toBe(2);
    expect(loadDocumentMock).toHaveBeenCalledTimes(3);
  });
});
