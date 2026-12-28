import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

// "Dim pages" on a made-up notice with a photo, a red logo, red text, a
// table with zebra rows, a highlight and a scanned page (see
// fixtures/make_colour_notice.py, which these positions come from). The
// filter is applied by the browser as it paints, so the checks look at
// screenshots, not at the canvas.
const fixture = readFileSync(new URL("./fixtures/colour-notice.pdf", import.meta.url));
const WIDTH = 595;
const HEIGHT = 842;

// Boxes in PDF points: x, y from the bottom left, width, height.
const PAPER = [470, 450, 90, 50];
const PHOTO = [50, 300, 200, 125];
const LOGO = [50, 752, 96, 64];
const RED_TEXT = [50, 716, 260, 16];
const HEADER_ROW = [300, 620, 100, 22];
const ZEBRA_ROW = [300, 598, 100, 22];
const WHITE_ROW = [300, 576, 100, 22];
// The end of the highlighted line, past its text.
const HIGHLIGHT = [282, 672, 18, 18];
const BOX_EDGE = [330, 300, 4, 80];

async function openFixture(page) {
  // The demo's library rules notice, swapped for the fixture.
  await page.route("**/library-rules.pdf", (route) =>
    route.fulfill({ body: fixture, contentType: "application/pdf" }),
  );
  await page.goto("/#notice=4&page=1");
  const first = page.locator('.ptk-viewer .ptk-page[data-page="1"]');
  await expect(first.locator(".textLayer .ptk-block").first()).toBeAttached({ timeout: 15_000 });
  return first;
}

// The colours in a screenshot of `element`: for each box, its average colour
// and the colours of its pixels, read back in the browser.
async function look(page, element, boxes) {
  const png = (await element.screenshot({ animations: "disabled" })).toString("base64");
  const size = await element.boundingBox();
  return page.evaluate(
    async ({ png, boxes, scaleX, scaleY }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${png}`;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext("2d");
      context.drawImage(image, 0, 0);
      return boxes.map(([x, y, width, height]) => {
        // Inset by a pixel, to stay clear of edges.
        const left = Math.round(x * scaleX) + 1;
        const top = Math.round(y * scaleY) + 1;
        const w = Math.max(1, Math.round(width * scaleX) - 2);
        const h = Math.max(1, Math.round(height * scaleY) - 2);
        const { data } = context.getImageData(left, top, w, h);
        const pixels = [];
        for (let i = 0; i < data.length; i += 4) pixels.push([data[i], data[i + 1], data[i + 2]]);
        const mean = [0, 1, 2].map((c) => pixels.reduce((sum, p) => sum + p[c], 0) / pixels.length);
        return { mean, pixels };
      });
    },
    {
      png,
      // From points (y up) to screenshot pixels (y down).
      boxes: boxes.map(([x, y, width, height]) => [x, HEIGHT - y - height, width, height]),
      scaleX: (size.width / WIDTH) * (await page.evaluate(() => window.devicePixelRatio)),
      scaleY: (size.height / HEIGHT) * (await page.evaluate(() => window.devicePixelRatio)),
    },
  );
}

const meanDifference = (a, b) =>
  a.pixels.reduce(
    (sum, p, i) => sum + p.reduce((s, c, j) => s + Math.abs(c - b.pixels[i][j]), 0),
    0,
  ) /
  (a.pixels.length * 3);
const brightness = ([r, g, b]) => (r + g + b) / 3;
const isRed = ([r, g, b]) => r > 150 && r > g + 90 && r > b + 90;

async function dim(page) {
  const button = page.getByRole("button", { name: "Dim pages" });
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "true");
  // The photos and highlight are found just after the page is dimmed.
  await expect(page.locator('.ptk-page[data-page="1"] .ptk-dim-filter')).toBeAttached();
}

test.describe("Dim pages keeps colours", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 1200 });
  });

  test("dims the paper and text, and leaves the photo and logo as they are", async ({
    page,
    browserName,
  }) => {
    const first = await openFixture(page);
    const boxes = [PAPER, PHOTO, LOGO];
    const [paper, photo, logo] = await look(page, first, boxes);
    expect(brightness(paper.mean)).toBeGreaterThan(250);

    await dim(page);
    const [dimPaper, dimPhoto, dimLogo] = await look(page, first, boxes);
    // #181818, give or take.
    for (const c of dimPaper.mean) expect(Math.abs(c - 24)).toBeLessThan(3);
    // Pixel for pixel the same as before.
    expect(meanDifference(dimPhoto, photo)).toBeLessThan(1);
    // WebKit blends 1px anti-aliased edges differently when compositing objectBoundingBox
    // <feComponentTransfer> crops over <feMergeNode in="dimmed"> (~1.7 mean RGB diff vs <1).
    expect(meanDifference(dimLogo, logo)).toBeLessThan(browserName === "webkit" ? 2 : 1);
    expect(dimLogo.pixels.filter(isRed).length).toBeGreaterThan(dimLogo.pixels.length / 2);
  });

  test("keeps red text red and readable", async ({ page }) => {
    const first = await openFixture(page);
    await dim(page);
    const [text] = await look(page, first, [RED_TEXT]);
    const red = text.pixels.filter(isRed);
    expect(red.length).toBeGreaterThan(200);
    // Lighter than the page, as text should be.
    expect(Math.max(...red.map(brightness))).toBeGreaterThan(90);
  });

  test("keeps the zebra rows and the yellow header visible as darker tints", async ({ page }) => {
    const first = await openFixture(page);
    await dim(page);
    const [header, zebra, white] = await look(page, first, [HEADER_ROW, ZEBRA_ROW, WHITE_ROW]);
    expect(brightness(white.mean)).toBeLessThan(30);
    expect(brightness(zebra.mean) - brightness(white.mean)).toBeGreaterThan(8);
    expect(brightness(header.mean) - brightness(white.mean)).toBeGreaterThan(8);
    // Yellowish, not grey.
    expect(header.mean[0] - header.mean[2]).toBeGreaterThan(4);
  });

  test("keeps the highlight and the box annotation in their colours", async ({ page }) => {
    const first = await openFixture(page);
    await dim(page);
    const [highlight, box] = await look(page, first, [HIGHLIGHT, BOX_EDGE]);
    const [r, g, b] = highlight.mean;
    // Yellow, a little darker than on paper, so it isn't glaring.
    expect(r).toBeGreaterThan(150);
    expect(g).toBeGreaterThan(150);
    expect(r - b).toBeGreaterThan(60);
    expect(box.pixels.some(isRed)).toBe(true);
  });

  test("dims a scanned page like any other page", async ({ page }) => {
    await openFixture(page);
    const second = page.locator('.ptk-viewer .ptk-page[data-page="2"]');
    await second.scrollIntoViewIfNeeded();
    await expect(second.locator("canvas[role='img']")).toBeAttached();
    // Most of the scan is paper, so the middle pixel by brightness is paper.
    const paper = async () => {
      const [{ pixels }] = await look(page, second, [[300, 300, 200, 300]]);
      const sorted = pixels.map(brightness).sort((a, b) => a - b);
      return sorted[Math.floor(sorted.length / 2)];
    };
    expect(await paper()).toBeGreaterThan(220);

    await page.getByRole("button", { name: "Dim pages" }).click();
    // Its paper is off-white, so it's a shade lighter than #181818 (see dimColors.js).
    await expect.poll(paper).toBeLessThan(60);
  });

  test("prints the pages as they are", async ({ page }) => {
    const first = await openFixture(page);
    const boxes = [PAPER, RED_TEXT, ZEBRA_ROW];
    const before = await look(page, first, boxes);
    await dim(page);
    await page.emulateMedia({ media: "print" });
    const printed = await look(page, first, boxes);
    before.forEach((box, i) => expect(meanDifference(printed[i], box)).toBeLessThan(1));
  });
});

// Presses Tab until target has focus.
async function tabTo(page, target) {
  for (let i = 0; i < 30; i += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

// WCAG contrast of two "rgb(r, g, b)" colours.
function contrast(a, b) {
  const luminance = (color) => {
    const [r, g, b] = color
      .match(/\d+(\.\d+)?/g)
      .slice(0, 3)
      .map((c) => {
        const s = Number(c) / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

test("text and ticks added in Fill in mode show up on a dimmed page, and the copy is the same", async ({
  page,
}) => {
  const samples = JSON.parse(readFileSync(new URL("../../samples/index.json", import.meta.url)));
  const form = samples.find((notice) => notice.file === "tour-application-flat.pdf");
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`/#notice=${form.id}&page=1`);
  const viewer = page.locator(".ptk-viewer");
  const first = viewer.locator('.ptk-page[data-page="1"]');
  await expect(first.locator(".textLayer .ptk-block").first()).toBeAttached();

  // Text after "Name of the student", and a tick before "Train".
  await viewer.getByRole("button", { name: "Fill in" }).click();
  const beside = async (words, dx) => {
    const box = await first.locator(".textLayer span", { hasText: words }).first().boundingBox();
    return [dx > 0 ? box.x + box.width + dx : box.x + dx, box.y + box.height / 2];
  };
  await page.mouse.click(...(await beside("Name of the student", 12)));
  const text = first.getByRole("textbox", { name: "Text on page 1" });
  await page.keyboard.type("Ravi Kumar");
  await viewer.getByRole("button", { name: "Tick" }).click();
  await page.mouse.click(...(await beside("Train", -10)));
  const tick = first.getByRole("button", { name: /^Tick\. / });
  await expect(tick).toBeFocused();

  const download = async () => {
    const [saved] = await Promise.all([
      page.waitForEvent("download"),
      viewer.getByRole("button", { name: "Download" }).click(),
    ]);
    return readFileSync(await saved.path());
  };
  const undimmed = await download();

  await page.getByRole("button", { name: "Dim pages" }).click();
  await expect(viewer).toHaveAttribute("data-dim-pages", "true");
  // The dimmed page's paper (see dimColors.js).
  const paper = "rgb(24, 24, 24)";
  const style = (locator, property) =>
    locator.evaluate((element, name) => getComputedStyle(element)[name], property);
  // As easy to read as the page's own text.
  expect(contrast(await style(text, "color"), paper)).toBeGreaterThanOrEqual(7);
  expect(contrast(await style(tick.locator("path"), "stroke"), paper)).toBeGreaterThanOrEqual(7);
  // And the focus outlines stand out, reached from the keyboard.
  await text.focus();
  expect(contrast(await style(text, "outlineColor"), paper)).toBeGreaterThanOrEqual(3);
  await tabTo(page, tick);
  expect(contrast(await style(tick, "outlineColor"), paper)).toBeGreaterThanOrEqual(3);

  // The copy is drawn the same, in black, whether the pages are dimmed or not.
  expect(Buffer.compare(await download(), undimmed)).toBe(0);
});

test("scrolls a long notice smoothly with dimming enabled", async ({ page, browserName }) => {
  const samples = JSON.parse(readFileSync(new URL("../../samples/index.json", import.meta.url)));
  const handbook = samples.find((notice) => notice.file === "hostel-mess-handbook.pdf");
  await page.setViewportSize({ width: 1000, height: 900 });
  await page.goto(`/#notice=${handbook.id}&page=1`);
  const viewer = page.locator(".ptk-viewer");
  await expect(
    viewer.locator('.ptk-page[data-page="1"] .textLayer .ptk-block').first(),
  ).toBeAttached();

  await page.getByRole("button", { name: "Dim pages" }).click();
  await expect(viewer).toHaveAttribute("data-dim-pages", "true");
  await expect(viewer.locator(".ptk-dim-filter").first()).toBeAttached();

  const start = Date.now();
  for (let pageNum = 2; pageNum <= 5; pageNum += 1) {
    const target = viewer.locator(`.ptk-page[data-page="${pageNum}"]`);
    await target.scrollIntoViewIfNeeded();
    await expect(target.locator("canvas")).toBeAttached();
    await expect(target.locator(".textLayer .ptk-block").first()).toBeAttached();
  }
  const elapsedMs = Date.now() - start;
  console.log(`[${browserName}] Scrolled pages 1->5 with Dim pages on in ${elapsedMs}ms`);
  expect(elapsedMs).toBeLessThan(15_000);
});
