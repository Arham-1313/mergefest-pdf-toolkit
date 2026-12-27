import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { layoutPages, PAGE_GAP } from "../src/layout.js";
import PdfViewer from "../src/PdfViewer.jsx";
import { loadDocument } from "../src/pdfjs.js";
import { fakePdf, loadingTask } from "./fakePdf.js";

vi.mock("../src/pdfjs.js", () => ({
  loadDocument: vi.fn(),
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

const PAGE = { width: 600, height: 800, text: "Sample notice text" };
const pages = (count) => Array(count).fill(PAGE);
// Page 8, 600 points up its height: 200 down from its top at 100%.
const LEAVE_RULES = [7, { name: "XYZ" }, 0, 600, null];

const toolbarButton = () => screen.getByRole("button", { name: "Contents" });
// Found by class, so the closed contents can be checked to be out of sight too.
const contents = () => document.querySelector(".ptk-contents");
// The live region alternates a no-break space after the words.
const announcement = () => document.querySelector('[role="status"]').textContent.trim();
const findPage = (label) => screen.findByRole("textbox", { name: "Page", description: label });

function open(pdf, props = {}) {
  loadDocument.mockImplementation(() => loadingTask(pdf));
  return render(<PdfViewer url="/handbook.pdf" {...props} />);
}

async function opened(pdf, props) {
  const user = userEvent.setup();
  open(pdf, props);
  await user.click(await screen.findByRole("button", { name: "Contents" }));
  return user;
}

beforeEach(() => {
  loadDocument.mockReset();
});

describe("the contents", () => {
  it("is only offered for a PDF that has an outline", async () => {
    open(fakePdf(pages(3)));
    await findPage("Page 1 of 3");
    expect(screen.queryByRole("button", { name: "Contents" })).toBeNull();
  });

  it.each([[[]], [null]])("is not offered for an outline of %j", async (outline) => {
    open(fakePdf(pages(3), { outline }));
    await findPage("Page 1 of 3");
    expect(screen.queryByRole("button", { name: "Contents" })).toBeNull();
  });

  it("is offered when only some entries can be shown", async () => {
    open(fakePdf(pages(3), { outline: [7, null, { title: "Only this one" }] }));

    await screen.findByRole("button", { name: "Contents" });
  });

  it("is not kept from the last document when another has none", async () => {
    const first = fakePdf(pages(3), { outline: [{ title: "Rules", dest: LEAVE_RULES }] });
    const { rerender } = open(first);
    await screen.findByRole("button", { name: "Contents" });

    loadDocument.mockImplementation(() => loadingTask(fakePdf(pages(3))));
    rerender(<PdfViewer url="/other.pdf" />);

    await waitFor(() => expect(screen.queryByRole("button", { name: "Contents" })).toBeNull());
  });

  it("starts closed for another document handed in, even after being open for the last", async () => {
    // A document passed in doesn't change the viewer's key, so the viewer stays mounted.
    const user = userEvent.setup();
    const first = fakePdf(pages(3), { outline: [{ title: "Rules", dest: LEAVE_RULES }] });
    const { rerender } = render(<PdfViewer document={{ pdf: first }} />);
    await user.click(await screen.findByRole("button", { name: "Contents" }));
    expect(contents()).toBeVisible();

    const second = fakePdf(pages(3), { outline: [{ title: "Other rules", dest: LEAVE_RULES }] });
    rerender(<PdfViewer document={{ pdf: second }} />);

    await screen.findByRole("button", { name: "Other rules", hidden: true });
    expect(toolbarButton()).toHaveAttribute("aria-expanded", "false");
    expect(contents()).not.toBeVisible();
  });

  it("opens from the toolbar, moves focus to the first entry and closes with Escape", async () => {
    const user = await opened(
      fakePdf(pages(12), {
        outline: [
          { title: "Mess rules", dest: [1, { name: "Fit" }] },
          { title: "Leave rules", dest: LEAVE_RULES },
        ],
      }),
    );

    expect(toolbarButton()).toHaveAttribute("aria-expanded", "true");
    expect(toolbarButton()).toHaveAttribute("aria-controls", contents().id);
    // The button is alone, and just an icon, in a group of its own.
    expect(toolbarButton().parentElement).toHaveClass("ptk-toolbar-group");
    expect(toolbarButton().parentElement).not.toHaveClass("ptk-page-controls");
    expect(toolbarButton().parentElement.textContent).toBe("");
    expect(screen.getByRole("navigation", { name: "Contents" })).toBe(contents());
    expect(contents()).toBeVisible();
    expect(within(contents()).getByText("Contents")).toBeVisible();
    await waitFor(() => expect(screen.getByRole("button", { name: "Mess rules" })).toHaveFocus());

    await user.keyboard("{Escape}");

    expect(toolbarButton()).toHaveAttribute("aria-expanded", "false");
    expect(contents()).not.toBeVisible();
    expect(toolbarButton()).toHaveFocus();
  });

  it("closes with its own button, and the toolbar button toggles it", async () => {
    const user = await opened(fakePdf(pages(3), { outline: [{ title: "Rules", dest: [1, {}] }] }));

    await user.click(screen.getByRole("button", { name: "Close contents" }));
    expect(contents()).not.toBeVisible();
    expect(toolbarButton()).toHaveFocus();

    await user.click(toolbarButton());
    expect(contents()).toBeVisible();
    await user.click(toolbarButton());
    expect(contents()).not.toBeVisible();
  });

  it.each(["direct", "named"])(
    "goes to a page that hasn't been drawn, from a %s destination",
    async (type) => {
      const onPageChange = vi.fn();
      const pdf = fakePdf(pages(12), {
        outline: [{ title: "Leave rules", dest: type === "named" ? "LeaveRules" : LEAVE_RULES }],
      });
      pdf.getDestination = vi.fn(async () => LEAVE_RULES);
      const user = await opened(pdf, { onPageChange });
      expect(pdf.pages[7].render).not.toHaveBeenCalled();

      await user.click(screen.getByRole("button", { name: "Leave rules" }));

      await findPage("Page 8 of 12");
      expect(onPageChange).toHaveBeenLastCalledWith(8);
      if (type === "named") expect(pdf.getDestination).toHaveBeenCalledWith("LeaveRules");
      await waitFor(() => expect(pdf.pages[7].render).toHaveBeenCalled());
      const layout = layoutPages(
        pages(12).map(({ width, height }) => ({ width, height })),
        1,
      );
      expect(document.querySelector(".ptk-scroll").scrollTop).toBe(layout[7].top - PAGE_GAP + 200);
      // Beside the pages, the contents stay open, with focus where it was.
      expect(contents()).toBeVisible();
      expect(screen.getByRole("button", { name: "Leave rules" })).toHaveFocus();
      expect(announcement()).toContain("Page 8 of 12");
    },
  );

  it("goes to a page given as a reference to it", async () => {
    const ref = { num: 52, gen: 0 };
    const pdf = fakePdf(pages(12), {
      outline: [{ title: "By reference", dest: [ref, { name: "XYZ" }, 0, 600, null] }],
    });
    pdf.getPageIndex = vi.fn(async () => 7);
    const user = await opened(pdf);

    await user.click(screen.getByRole("button", { name: "By reference" }));

    await findPage("Page 8 of 12");
    expect(pdf.getPageIndex).toHaveBeenCalledWith(ref);
  });

  it("says when an entry's destination is broken, and the other entries still work", async () => {
    const pdf = fakePdf(pages(12), {
      outline: [
        { title: "Lost", dest: "NoSuchName" },
        { title: "Past the end", dest: [99, { name: "Fit" }] },
        { title: "Leave rules", dest: LEAVE_RULES },
      ],
    });
    pdf.getDestination = vi.fn(async () => null);
    const user = await opened(pdf);

    await user.click(screen.getByRole("button", { name: "Lost" }));
    await waitFor(() => expect(announcement()).toBe("Couldn't open Lost"));
    await user.click(screen.getByRole("button", { name: "Past the end" }));
    await waitFor(() => expect(announcement()).toBe("Couldn't open Past the end"));
    expect(contents()).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Leave rules" }));
    await findPage("Page 8 of 12");
  });

  it("opens and closes nested entries, which are only in the page while open", async () => {
    const user = await opened(
      fakePdf(pages(3), {
        outline: [
          {
            title: "Leave rules",
            dest: [0, {}],
            count: -2,
            items: [
              { title: "Short leave", dest: [1, {}] },
              {
                title: "Long leave",
                dest: [2, {}],
                count: 1,
                items: [{ title: "Medical leave", dest: [2, {}] }],
              },
            ],
          },
          {
            title: "Opens by itself",
            dest: [0, {}],
            count: 1,
            items: [{ title: "Shown", dest: [0, {}] }],
          },
        ],
      }),
    );

    expect(screen.queryByRole("button", { name: "Short leave" })).toBeNull();
    expect(screen.getByRole("button", { name: "Shown" })).toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "Sections of Leave rules" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Short leave" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Medical leave" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sections of Long leave" }));
    expect(screen.queryByRole("button", { name: "Medical leave" })).toBeNull();

    await user.click(toggle);
    expect(screen.queryByRole("button", { name: "Short leave" })).toBeNull();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps what you opened when you close and open the contents again", async () => {
    const user = await opened(
      fakePdf(pages(3), {
        outline: [
          { title: "Rules", dest: [0, {}], count: -1, items: [{ title: "Inner", dest: [1, {}] }] },
        ],
      }),
    );
    await user.click(screen.getByRole("button", { name: "Sections of Rules" }));

    await user.click(toolbarButton());
    await user.click(toolbarButton());

    expect(screen.getByRole("button", { name: "Inner" })).toBeVisible();
  });

  it("follows a website only by the rule for links in a PDF", async () => {
    await opened(
      fakePdf(pages(3), {
        outline: [
          { title: "Registration site", url: "https://example.com/register" },
          { title: "Ask the warden", url: "mailto:warden@example.com" },
          { title: "Script", url: "javascript:alert(1)" },
          { title: "No target" },
        ],
      }),
    );

    const site = screen.getByRole("link", { name: /^Registration site/ });
    expect(site).toHaveAttribute("href", "https://example.com/register");
    expect(site).toHaveAttribute("target", "_blank");
    expect(site).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("link", { name: /^Ask the warden/ })).not.toHaveAttribute("target");
    expect(screen.queryByRole("link", { name: /Script/ })).toBeNull();
    expect(screen.getByText("Script")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "No target" })).toBeNull();
    expect(screen.getByText("No target")).toBeInTheDocument();
  });

  it("opens 500 entries at once", async () => {
    const outline = Array.from({ length: 100 }, (_, i) => ({
      title: `Chapter ${i}`,
      dest: [i % 3, {}],
      items: Array.from({ length: 4 }, (__, j) => ({ title: `Section ${i}.${j}`, dest: [0, {}] })),
    }));
    const user = userEvent.setup();
    open(fakePdf(pages(3), { outline }));
    const button = await screen.findByRole("button", { name: "Contents" });

    const started = performance.now();
    await user.click(button);

    expect(screen.getAllByRole("button", { name: /^Chapter \d+$/ })).toHaveLength(100);
    // Their sections are not in the page until a chapter is opened.
    expect(screen.queryByRole("button", { name: /^Section / })).toBeNull();
    expect(performance.now() - started).toBeLessThan(2000);
  });

  describe("in a narrow viewer", () => {
    beforeEach(() => {
      // jsdom has no layout, so pretend every element is 320px wide.
      Object.defineProperty(HTMLElement.prototype, "clientWidth", {
        configurable: true,
        get: () => 320,
      });
    });

    afterEach(() => {
      delete HTMLElement.prototype.clientWidth;
    });

    it("covers the pages, and closes once an entry is chosen", async () => {
      const pdf = fakePdf(pages(12), { outline: [{ title: "Leave rules", dest: LEAVE_RULES }] });
      const user = await opened(pdf);

      expect(contents()).toHaveAttribute("data-overlay", "true");
      expect(document.querySelector(".ptk-body")).toHaveAttribute("data-contents", "overlay");

      await user.click(screen.getByRole("button", { name: "Leave rules" }));

      await findPage("Page 8 of 12");
      expect(contents()).not.toBeVisible();
      expect(toolbarButton()).toHaveAttribute("aria-expanded", "false");
      expect(toolbarButton()).toHaveFocus();
      expect(document.querySelector(".ptk-body")).not.toHaveAttribute("data-contents");
    });

    it("stays open when the entry's destination is broken", async () => {
      const pdf = fakePdf(pages(12), { outline: [{ title: "Lost", dest: [99, {}] }] });
      const user = await opened(pdf);

      await user.click(screen.getByRole("button", { name: "Lost" }));

      await waitFor(() => expect(announcement()).toBe("Couldn't open Lost"));
      expect(contents()).toBeVisible();
    });
  });

  describe("in a viewer of 500px", () => {
    beforeEach(() => {
      Object.defineProperty(HTMLElement.prototype, "clientWidth", {
        configurable: true,
        get: () => 500,
      });
    });

    afterEach(() => {
      delete HTMLElement.prototype.clientWidth;
    });

    it("makes room for the contents button by switching to the compact toolbar sooner", async () => {
      const plain = open(fakePdf(pages(3)));
      await findPage("Page 1 of 3");
      expect(document.querySelector(".ptk-toolbar")).not.toHaveClass("ptk-toolbar-compact");
      expect(document.querySelector(".ptk-toolbar")).not.toHaveClass("ptk-toolbar-contents");
      plain.unmount();

      open(fakePdf(pages(3), { outline: [{ title: "Rules", dest: LEAVE_RULES }] }));
      await screen.findByRole("button", { name: "Contents" });
      expect(document.querySelector(".ptk-toolbar")).toHaveClass("ptk-toolbar-compact");
      expect(document.querySelector(".ptk-toolbar")).toHaveClass("ptk-toolbar-contents");
    });
  });

  describe("in a wide viewer", () => {
    beforeEach(() => {
      Object.defineProperty(HTMLElement.prototype, "clientWidth", {
        configurable: true,
        get: () => 900,
      });
    });

    afterEach(() => {
      delete HTMLElement.prototype.clientWidth;
    });

    it("sits beside the pages", async () => {
      await opened(fakePdf(pages(3), { outline: [{ title: "Rules", dest: [1, {}] }] }));

      expect(contents()).not.toHaveAttribute("data-overlay");
      expect(document.querySelector(".ptk-body")).toHaveAttribute("data-contents", "side");
    });
  });
});
