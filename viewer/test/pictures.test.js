import { describe, expect, it } from "vitest";

import { highlightBoxes, imageBoxes, pagePictures, SCAN_COVERAGE } from "../src/pictures.js";

// A US Letter page at scale 1, like PDF.js's viewport: y goes down.
const viewport = {
  width: 612,
  height: 792,
  convertToViewportPoint: (x, y) => [x, 792 - y],
};

// PDF.js's image coordinates: three corners per image, in fractions.
const image = (left, top, width, height) => [left, top, left + width, top, left, top + height];

describe("imageBoxes", () => {
  it("turns each image's corners into a box", () => {
    expect(imageBoxes(new Float32Array(image(0.25, 0.5, 0.5, 0.25)))).toEqual([
      { kind: "image", left: 0.25, top: 0.5, width: 0.5, height: 0.25 },
    ]);
  });

  it("boxes a rotated image, and keeps boxes on the page", () => {
    // Turned a quarter: corners (0.5, 0.2), (0.5, 0.6), (0.2, 0.2).
    const [rotated] = imageBoxes([0.5, 0.2, 0.5, 0.6, 0.2, 0.2]);
    expect(rotated.left).toBeCloseTo(0.2);
    expect(rotated.top).toBeCloseTo(0.2);
    expect(rotated.width).toBeCloseTo(0.3);
    expect(rotated.height).toBeCloseTo(0.4);
    expect(imageBoxes(image(-0.5, 0.9, 1, 0.5))).toEqual([
      { kind: "image", left: 0, top: 0.9, width: 0.5, height: expect.closeTo(0.1) },
    ]);
  });

  it("has nothing for a page that hasn't been drawn", () => {
    expect(imageBoxes(null)).toEqual([]);
    expect(imageBoxes(undefined)).toEqual([]);
  });
});

describe("highlightBoxes", () => {
  it("has a box per highlighted line, the right way up", () => {
    const highlight = {
      subtype: "Highlight",
      annotationFlags: 4,
      rect: [48, 600, 300, 690],
      // Two lines: 672-690 and 600-618.
      quadPoints: [48, 690, 300, 690, 48, 672, 300, 672, 48, 618, 200, 618, 48, 600, 200, 600],
    };
    const [first, second] = highlightBoxes([highlight], viewport);
    expect(first.left).toBeCloseTo(48 / 612);
    expect(first.top).toBeCloseTo(102 / 792);
    expect(first.width).toBeCloseTo(252 / 612);
    expect(first.height).toBeCloseTo(18 / 792);
    expect(second.width).toBeCloseTo(152 / 612);
  });

  it("uses the rectangle without quad points, and skips hidden and other annotations", () => {
    const boxes = highlightBoxes(
      [
        { subtype: "Highlight", rect: [0, 0, 306, 396] },
        { subtype: "Highlight", rect: [0, 0, 100, 100], annotationFlags: 2 },
        { subtype: "Highlight", rect: [0, 0, 100, 100], annotationFlags: 32 },
        { subtype: "Square", rect: [0, 0, 100, 100] },
        { subtype: "Link", rect: [0, 0, 100, 100] },
      ],
      viewport,
    );
    expect(boxes).toEqual([{ kind: "highlight", left: 0, top: 0.5, width: 0.5, height: 0.5 }]);
  });
});

describe("pagePictures", () => {
  it("keeps photos and logos, and leaves out icons too small to matter", () => {
    const pictures = pagePictures({
      imageCoordinates: [...image(0.1, 0.1, 0.3, 0.2), ...image(0.5, 0.5, 0.01, 0.01)],
      annotations: [],
      viewport,
    });
    expect(pictures).toHaveLength(1);
    // A hair inside the image, so the paper round it stays dimmed.
    expect(pictures[0].left).toBeGreaterThan(0.1);
    expect(pictures[0].left).toBeLessThan(0.102);
    expect(pictures[0].width).toBeGreaterThan(0.296);
  });

  it(`treats images covering ${SCAN_COVERAGE * 100}% of the page or more as a scan, and dims it`, () => {
    expect(pagePictures({ imageCoordinates: image(0, 0, 1, 1) })).toEqual([]);
    // A scan in two halves.
    expect(
      pagePictures({ imageCoordinates: [...image(0, 0, 1, 0.5), ...image(0, 0.5, 1, 0.5)] }),
    ).toEqual([]);
    // A big photo on a page is still a photo.
    expect(pagePictures({ imageCoordinates: image(0.1, 0.1, 0.8, 0.8) })).toHaveLength(1);
  });

  it("keeps a scan's highlights", () => {
    const pictures = pagePictures({
      imageCoordinates: image(0, 0, 1, 1),
      annotations: [{ subtype: "Highlight", rect: [0, 0, 306, 396] }],
      viewport,
    });
    expect(pictures.map((p) => p.kind)).toEqual(["highlight"]);
  });

  it("keeps at most 40, the biggest first", () => {
    const many = [];
    for (let i = 0; i < 50; i += 1) many.push(...image(0, i / 50, 0.1 + i / 1000, 0.015));
    const pictures = pagePictures({ imageCoordinates: many });
    expect(pictures).toHaveLength(40);
    expect(pictures[0].width).toBeGreaterThan(pictures[39].width);
  });
});
