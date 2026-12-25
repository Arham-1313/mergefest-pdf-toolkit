import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../demo/App.jsx";

vi.mock("../src/index.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    PdfCompare: ({ oldTitle }) => <section aria-label="Comparison">{oldTitle}</section>,
    PdfViewer: ({ title, initialPage, onPageChange }) => (
      <section aria-label="Open PDF">
        <p>{`${title}, initial page ${initialPage}`}</p>
        <button type="button" onClick={() => onPageChange(2)}>
          Go to page 2
        </button>
      </section>
    ),
  };
});

const notices = [
  { id: 1, title: "Exam schedule", uploadedAt: "2026-12-01", pageCount: 3, fileUrl: "/exam.pdf" },
  {
    id: 2,
    title: "Library rules",
    uploadedAt: "2026-12-01",
    pageCount: 2,
    fileUrl: "/library.pdf",
  },
];
const olderNotice = { id: 91, title: "Older notice", pageCount: 4, fileUrl: "/older.pdf" };

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      if (url === "/api/pdf/documents/") return Response.json({ results: notices });
      if (url === "/api/pdf/documents/91/") return Response.json(olderNotice);
      if (url === "/api/pdf/search/?q=older") {
        return Response.json({
          results: [{ document: olderNotice, page: 3, snippet: "An older notice" }],
        });
      }
      return new Response(null, { status: 404 });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("shareable demo URLs", () => {
  it("opens the linked notice and page on load", async () => {
    window.history.replaceState(null, "", "#notice=2&page=2");
    render(<App />);

    expect(await screen.findByText("Library rules, initial page 2")).toBeVisible();
    expect(window.location.hash).toBe("#notice=2&page=2");
  });

  it("opens the first notice at page one for an unknown ID", async () => {
    window.history.replaceState(null, "", "#notice=999&page=3");
    render(<App />);

    expect(await screen.findByText("Exam schedule, initial page 1")).toBeVisible();
    expect(window.location.hash).toBe("#notice=1&page=1");
  });

  it("keeps the page shareable and restores it with Back and Forward", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText("Exam schedule, initial page 1");
    const firstHistoryLength = window.history.length;

    await user.click(screen.getByRole("button", { name: "Go to page 2" }));
    expect(window.location.hash).toBe("#notice=1&page=2");
    expect(window.history.length).toBe(firstHistoryLength);

    await user.click(screen.getByRole("button", { name: /Library rules/ }));
    expect(window.location.hash).toBe("#notice=2&page=1");
    expect(window.history.length).toBe(firstHistoryLength + 1);

    window.history.back();
    expect(await screen.findByText("Exam schedule, initial page 2")).toBeVisible();
    window.history.forward();
    expect(await screen.findByText("Library rules, initial page 1")).toBeVisible();
  });

  it("links directly to a search result outside the notice list", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<App />);
    await user.type(await screen.findByRole("searchbox"), "older");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(await screen.findByRole("button", { name: /Older notice.*Page 3/i }));
    expect(window.location.hash).toBe("#notice=91&page=3");
    expect(screen.getByText("Older notice, initial page 3")).toBeVisible();

    unmount();
    render(<App />);
    await waitFor(() => expect(screen.getByText("Older notice, initial page 3")).toBeVisible());
  });
});

describe("phone layout", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: true })),
    );
  });

  const layout = () => document.querySelector(".demo");

  it("starts on the list and returns to it with Back", async () => {
    const user = userEvent.setup();
    render(<App />);
    const notice = await screen.findByRole("button", { name: /Library rules/ });
    expect(layout()).not.toHaveClass("viewing");
    expect(window.location.hash).toBe("");

    await user.click(notice);
    expect(layout()).toHaveClass("viewing");

    await user.click(screen.getByRole("button", { name: /Back/ }));
    await waitFor(() => expect(layout()).not.toHaveClass("viewing"));
    expect(window.location.hash).toBe("");
  });

  it("goes back to the list from a shared link", async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, "", "#notice=2&page=1");
    render(<App />);
    await screen.findByText("Library rules, initial page 1");
    expect(layout()).toHaveClass("viewing");

    await user.click(screen.getByRole("button", { name: /Back/ }));
    expect(layout()).not.toHaveClass("viewing");
    expect(window.location.hash).toBe("");
  });

  it("opens a comparison full screen and returns to the list", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("button", { name: /Library rules/ });

    await user.selectOptions(screen.getByLabelText("Old notice"), "/exam.pdf");
    await user.selectOptions(screen.getByLabelText("New notice"), "/library.pdf");
    await user.click(screen.getByRole("button", { name: "Compare" }));
    expect(screen.getByLabelText("Comparison")).toBeVisible();
    expect(layout()).toHaveClass("viewing");

    await user.click(screen.getByRole("button", { name: /Back/ }));
    expect(layout()).not.toHaveClass("viewing");
    expect(screen.queryByLabelText("Comparison")).toBeNull();
  });
});

describe("versions of a notice", () => {
  const latest = { ...notices[0], id: 7, title: "Revised: Exam schedule" };

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        if (url === "/api/pdf/documents/") return Response.json({ results: notices });
        if (url === "/api/pdf/documents/1/")
          return Response.json({ ...notices[0], replacedBy: latest, replaces: [] });
        if (url === "/api/pdf/documents/7/")
          return Response.json({
            ...latest,
            replacedBy: null,
            replaces: [{ ...notices[0], kind: "revision" }],
          });
        if (url === "/api/pdf/search/?q=exam")
          return Response.json({
            results: [{ document: latest, page: 1, snippet: "exam", olderVersions: 1 }],
          });
        if (url === "/api/pdf/search/?q=fee")
          return Response.json({
            results: [
              { document: latest, page: 8, snippet: "fee", matchingPages: 30 },
              { document: notices[0], page: 1, snippet: "fee", matchingPages: 2 },
              { document: latest, page: 15, snippet: "fee", matchingPages: 30 },
              { document: notices[1], page: 1, snippet: "fee", matchingPages: 1 },
            ],
          });
        if (url === "/api/pdf/search/?q=old+date")
          return Response.json({ results: [], replacedMatches: 1 });
        if (url === "/api/pdf/search/?q=old+date&all=1")
          return Response.json({
            results: [
              {
                document: notices[0],
                page: 1,
                snippet: "old date",
                olderVersions: 0,
                replaced: true,
              },
            ],
          });
        return new Response(null, { status: 404 });
      }),
    );
  });

  async function searchFor(query) {
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Search inside notices"), query);
    await user.click(screen.getByRole("button", { name: "Search" }));
    return user;
  }

  it("says how many more pages of a notice match, once for each notice", async () => {
    render(<App />);
    await searchFor("fee");

    expect(await screen.findByText("Page 15 · and 28 more pages")).toBeVisible();
    expect(screen.getAllByText(/^Page 1( |$)/).map((page) => page.textContent)).toEqual([
      "Page 1 · and 1 more page",
      "Page 1",
    ]);
    expect(screen.getByText("Page 8")).toBeVisible();
  });

  it("says that an open notice has been replaced, and opens the latest", async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, "", "#notice=1&page=1");
    render(<App />);

    expect(await screen.findByText("This notice has been replaced.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Open the latest version/ }));

    expect(await screen.findByText("Revised: Exam schedule, initial page 1")).toBeVisible();
    expect(screen.queryByText("This notice has been replaced.")).toBeNull();
  });

  it("shows how many older versions a result has, and opens them", async () => {
    render(<App />);
    const user = await searchFor("exam");

    await user.click(await screen.findByRole("button", { name: /Page 1 · 1 older version/ }));
    await user.click(await screen.findByText("1 older version"));
    await user.click(screen.getByRole("button", { name: "Exam schedule" }));

    expect(await screen.findByText("Exam schedule, initial page 1")).toBeVisible();
  });

  it("offers replaced notices when only they match", async () => {
    render(<App />);
    const user = await searchFor("old date");

    expect(await screen.findByText(/1 result in a notice that has been replaced/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Show replaced notices" }));

    expect(await screen.findByText("Replaced by a newer version")).toBeVisible();
  });
});

it("names notice buttons by title and date only", async () => {
  render(<App />);
  const button = await screen.findByRole("button", { name: /Exam schedule/ });

  expect(button).toHaveAccessibleName("Exam schedule1 Dec 2026 · 3 pages");
});
