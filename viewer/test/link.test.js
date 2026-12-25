import { describe, it, expect, vi } from "vitest";
import { safeLinkUrl, linkPosition, resolveDestination } from "../src/links.js";

describe("safeLinkUrl", () => {
  it.each(["https://example.com/", "http://example.com/", "mailto:office@example.com"])(
    "allows safe URL %s",
    (url) => {
      expect(safeLinkUrl(url)).toBe(url);
    },
  );

  it.each([
    "javascript:void(0)",
    "file:///test.pdf",
    "data:text/html,test",
    "invalid-url",
    "",
    null,
    undefined,
  ])("rejects unsafe or invalid URL %s", (url) => {
    expect(safeLinkUrl(url)).toBeNull();
  });
});

describe("linkPosition", () => {
  it("converts PDF coordinates into viewport coordinates", () => {
    const viewport = {
      transform: [1, 0, 0, -1, 0, 800],
    };

    expect(linkPosition([10, 700, 110, 720], viewport)).toEqual({
      left: 10,
      top: 80,
      width: 100,
      height: 20,
    });
  });

  it("scales link positions when zooming", () => {
    const viewport = {
      transform: [2, 0, 0, -2, 0, 1600],
    };

    expect(linkPosition([10, 700, 110, 720], viewport)).toEqual({
      left: 20,
      top: 160,
      width: 200,
      height: 40,
    });
  });
});

describe("resolveDestination", () => {
  it("resolves a direct destination", async () => {
    const pdf = { numPages: 10 };

    const result = await resolveDestination(pdf, [4, { name: "XYZ" }, 20, 500, null]);

    expect(result).toEqual({
      pageNumber: 5,
      type: "XYZ",
      args: [20, 500, null],
    });
  });

  it("resolves a destination using a page reference", async () => {
    const ref = { num: 15, gen: 0 };

    const pdf = {
      numPages: 10,
      getPageIndex: vi.fn(async () => 3),
    };

    const result = await resolveDestination(pdf, [ref, { name: "Fit" }]);

    expect(pdf.getPageIndex).toHaveBeenCalledWith(ref);
    expect(result.pageNumber).toBe(4);
  });

  it("resolves a named destination", async () => {
    const pdf = {
      numPages: 10,
      getDestination: vi.fn(async () => [6, { name: "XYZ" }, 0, 400, null]),
    };

    const result = await resolveDestination(pdf, "AnnexureII");

    expect(pdf.getDestination).toHaveBeenCalledWith("AnnexureII");

    expect(result).toEqual({
      pageNumber: 7,
      type: "XYZ",
      args: [0, 400, null],
    });
  });

  it("rejects a missing named destination", async () => {
    const pdf = {
      numPages: 10,
      getDestination: vi.fn(async () => null),
    };

    expect(await resolveDestination(pdf, "missing")).toBeNull();
  });

  it("rejects an out-of-range page", async () => {
    const pdf = { numPages: 10 };

    expect(await resolveDestination(pdf, [15, { name: "Fit" }])).toBeNull();
  });
});
