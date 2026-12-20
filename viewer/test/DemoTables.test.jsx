import React from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import App from "../demo/App.jsx";

vi.mock("../src/index.js", () => ({
  PdfThumbnail: () => null,
  PdfViewer: ({ title, initialPage }) => <p>{`${title}, initial page ${initialPage}`}</p>,
}));

const exam = { id: 1, title: "Exam schedule", uploadedAt: "2026-12-01", pageCount: 2 };
const library = { id: 2, title: "Library rules", uploadedAt: "2026-12-01", pageCount: 1 };
const columns = ["Date", "Forenoon (09:30-12:30)", "Afternoon (14:30-17:30)"];
const slotD3 = { document: exam, page: 2, columns, cells: ["19 Dec 2026", "", "Slot D3"] };
const examTable = {
  firstPage: 1,
  lastPage: 2,
  certain: true,
  columns,
  rows: [
    { page: 1, cells: ["12 Dec 2026", "Slot A1", "Slot B1"] },
    { page: 2, cells: ["19 Dec 2026", "Slot C2", "Slot D3"] },
  ],
};
const uncertainTable = { firstPage: 2, lastPage: 2, certain: false, reasons: ["No heading."] };

let tables;
let search;

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  tables = { 1: [], 2: [] };
  search = { results: [], tableRows: [] };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      if (url === "/api/pdf/documents/") return Response.json({ results: [exam, library] });
      if (url.startsWith("/api/pdf/search/")) return Response.json(search);
      const id = url.match(/documents\/(\d+)\/tables/)?.[1];
      return id
        ? Response.json({ results: await tables[id] })
        : new Response(null, { status: 404 });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function searchFor(query) {
  const user = userEvent.setup();
  await user.type(await screen.findByRole("searchbox"), query);
  await user.click(screen.getByRole("button", { name: "Search" }));
  return user;
}

function valueOf(heading) {
  return screen.getByText(heading).nextElementSibling;
}

it("shows a matching row with its headings and opens its page", async () => {
  search.tableRows = [slotD3];
  render(<App />);
  const user = await searchFor("slot d3");

  await screen.findByText("19 Dec 2026");
  expect(valueOf("Date")).toHaveTextContent("19 Dec 2026");
  expect(valueOf("Afternoon (14:30-17:30)")).toHaveTextContent("Slot D3");
  expect(valueOf("Afternoon (14:30-17:30)").querySelector("mark")).toHaveTextContent("Slot D3");
  expect(valueOf("Forenoon (09:30-12:30)")).toHaveTextContent("–");
  expect(screen.queryByText(/Nothing found/)).toBeNull();

  await user.click(screen.getByRole("button", { name: /Open page 2/ }));
  expect(screen.getByText("Exam schedule, initial page 2")).toBeVisible();
});

const page1 = { document: exam, page: 1, snippet: "Slot D3" };

it.each([
  [[slotD3], [], "1 table row found"],
  [[slotD3, slotD3], [page1], "2 table rows and 1 page found"],
  [[], [page1, page1], "2 pages found"],
])("counts what it found: %#", async (tableRows, pages, message) => {
  search = { results: pages, tableRows };
  render(<App />);
  await searchFor("Slot D3");

  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByText(/0 pages/)).toBeNull();
});

it("says so when neither pages nor rows are found", async () => {
  render(<App />);
  await searchFor("zzz");
  expect(await screen.findByText('Nothing found for "zzz".')).toBeVisible();
});

it("shows text from a PDF as text, not HTML", async () => {
  search.tableRows = [{ ...slotD3, cells: ["<img src=x>", "a & b", "(Slot D3) [x]"] }];
  const { container } = render(<App />);
  await searchFor("(Slot D3) [["); // typed as "(Slot D3) ["

  expect(await screen.findByText("<img src=x>")).toBeVisible();
  expect(valueOf("Afternoon (14:30-17:30)")).toHaveTextContent("(Slot D3) [x]");
  expect(container.querySelector("img")).toBeNull();
});

it("shows the open notice's tables as cards", async () => {
  tables[1] = [examTable];
  render(<App />);
  const user = userEvent.setup();

  await user.click(await screen.findByText("Read the table as cards"));
  await user.click(screen.getByRole("button", { name: /Open page 2/ }));
  expect(screen.getByText("Exam schedule, initial page 2")).toBeVisible();
});

it("only points to the page of a table that couldn't be read", async () => {
  tables[1] = [uncertainTable];
  render(<App />);

  const section = await screen.findByRole("region", { name: "Tables in this notice" });
  expect(section).toHaveTextContent("Page 2 has a table we couldn't read reliably.");
  expect(within(section).getByRole("button", { name: /Open page 2/ })).toBeVisible();
  expect(section.querySelector("details")).toBeNull();
});

it("ignores a slow answer for a notice that is no longer open", async () => {
  let answer;
  tables[1] = new Promise((resolve) => (answer = resolve));
  tables[2] = [uncertainTable];
  render(<App />);
  await screen.findByText("Exam schedule, initial page 1");

  await userEvent.setup().click(screen.getByRole("button", { name: /Library rules/ }));
  await screen.findByText(/couldn't read reliably/);
  answer([examTable]);
  await new Promise((resolve) => setTimeout(resolve, 20));

  expect(screen.queryByText("Read the table as cards")).toBeNull();
  expect(screen.getByText(/couldn't read reliably/)).toBeVisible();
});

it("does not ask for tables without the backend", async () => {
  fetch.mockImplementation(async (url) =>
    url.endsWith("index.json")
      ? Response.json([{ id: 1, title: "Sample", date: "2026-12-01", pageCount: 1, file: "a.pdf" }])
      : new Response("<html>", { headers: { "Content-Type": "text/html" } }),
  );
  render(<App />);

  expect(await screen.findByText("Sample, initial page 1")).toBeVisible();
  await waitFor(() => expect(screen.getByText(/Start the backend/)).toBeVisible());
  expect(fetch.mock.calls.some(([url]) => url.includes("/tables/"))).toBe(false);
});

it("on a phone, opens a matching row's notice full screen and goes back", async () => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: true })),
  );
  search.tableRows = [slotD3];
  tables[1] = [examTable];
  render(<App />);
  const user = await searchFor("Slot D3");
  const layout = document.querySelector(".demo");
  const list = within(document.querySelector(".demo-sidebar"));
  const notice = within(document.querySelector(".demo-main"));
  expect(layout).not.toHaveClass("viewing");

  // The first notice is already open behind the list, with its own cards.
  await list.findByText("19 Dec 2026");
  await user.click(list.getByRole("button", { name: /Open page 2/ }));
  expect(layout).toHaveClass("viewing");
  expect(notice.getByText("Exam schedule, initial page 2")).toBeVisible();
  expect(await notice.findByText("Read the table as cards")).toBeVisible();

  await user.click(notice.getByRole("button", { name: /Back/ }));
  await waitFor(() => expect(layout).not.toHaveClass("viewing"));
  expect(list.getByText("19 Dec 2026")).toBeVisible();
});
