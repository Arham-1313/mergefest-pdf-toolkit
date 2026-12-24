import { describe, expect, it } from "vitest";

import { DIM_PAGE_COLORS, dimColor, dimTables, luminance } from "../src/dimColors.js";

const hex = (value) => [1, 3, 5].map((i) => parseInt(value.slice(i, i + 2), 16));
const contrast = (a, b) => {
  const [high, low] = [a, b].map((rgb) => luminance(rgb.map((c) => c / 255))).sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
};
const WHITE = [255, 255, 255];
const PAGE = hex(DIM_PAGE_COLORS.background);

// Hue in degrees, for colours that have one.
function hue([r, g, b]) {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  if (max === min) return null;
  const d = max - min;
  let h;
  if (max === r) h = ((g - b) / d) % 6;
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return (h * 60 + 360) % 360;
}
const hueDistance = (a, b) => Math.min(Math.abs(a - b), 360 - Math.abs(a - b));

describe("dimColor", () => {
  it("turns white paper into the dark page and black text into light text", () => {
    expect(dimColor(WHITE)).toEqual(PAGE);
    expect(dimColor([0, 0, 0])).toEqual(hex(DIM_PAGE_COLORS.foreground));
  });

  it("keeps red text red, and readable on the dark page", () => {
    for (const red of [
      [255, 0, 0],
      [208, 0, 0],
      [200, 16, 46],
    ]) {
      const dimmed = dimColor(red);
      expect(hueDistance(hue(dimmed), hue(red)), String(red)).toBeLessThan(8);
      expect(dimmed[0]).toBeGreaterThan(dimmed[1] + 100);
      expect(contrast(dimmed, PAGE), String(red)).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("keeps blue links blue", () => {
    const dimmed = dimColor([0, 0, 238]);
    expect(hueDistance(hue(dimmed), 240)).toBeLessThan(25);
    expect(contrast(dimmed, PAGE)).toBeGreaterThanOrEqual(4.5);
  });

  it("keeps light fills, like zebra rows and light yellow, visible as darker tints", () => {
    for (const fill of ["#f2f2f2", "#fff2cc", "#e8f0fe", "#fde7e9"]) {
      const dimmed = dimColor(hex(fill));
      // Not the same as the page, and darker than the text.
      expect(contrast(dimmed, PAGE), fill).toBeGreaterThanOrEqual(1.1);
      expect(contrast(dimmed, PAGE), fill).toBeLessThan(2);
    }
    // Light yellow stays yellowish: more red and green than blue.
    const yellow = dimColor(hex("#fff2cc"));
    expect(yellow[0]).toBeGreaterThan(yellow[2]);
    expect(yellow[1]).toBeGreaterThan(yellow[2]);
  });

  it("keeps everything that was readable on paper readable on the dark page", () => {
    let worst = Infinity;
    for (let r = 0; r <= 255; r += 17) {
      for (let g = 0; g <= 255; g += 17) {
        for (let b = 0; b <= 255; b += 17) {
          if (contrast([r, g, b], WHITE) >= 4.5) {
            worst = Math.min(worst, contrast(dimColor([r, g, b]), PAGE));
          }
        }
      }
    }
    expect(worst).toBeGreaterThanOrEqual(4.5);
  });

  it("keeps greys in order: darker on paper is lighter on the dark page", () => {
    const greys = Array.from({ length: 52 }, (_, i) => dimColor([i * 5, i * 5, i * 5])[0]);
    greys.slice(1).forEach((grey, i) => expect(grey).toBeLessThanOrEqual(greys[i]));
  });
});

describe("dimTables", () => {
  it("has one value per input in each table, all between 0 and 1", () => {
    const tables = dimTables(64);
    for (const table of Object.values(tables)) {
      expect(table).toHaveLength(64);
      for (const value of table) {
        expect(value).toBeGreaterThanOrEqual(0);
        expect(value).toBeLessThanOrEqual(1);
      }
    }
  });
});
