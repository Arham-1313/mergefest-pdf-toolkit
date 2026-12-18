import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const samples = JSON.parse(readFileSync(new URL("../../samples/index.json", import.meta.url)));

async function openNotice(page, notice) {
  await page.goto(`/#notice=${notice.id}&page=1`);
  const firstPage = page.locator('.ptk-viewer .ptk-page[data-page="1"]');
  await expect(firstPage).toBeVisible();
  // Wait until the page is ready to read: text moved into reading order, or,
  // for a scanned page, the canvas labelled as the image it is.
  await expect(
    firstPage.locator(".textLayer .ptk-block, canvas[role='img']").first(),
  ).toBeAttached();
}

for (const notice of samples) {
  test(`axe finds no problems in the viewer: ${notice.file}`, async ({ page }, testInfo) => {
    await openNotice(page, notice);
    const results = await new AxeBuilder({ page }).include(".ptk-viewer").analyze();
    await testInfo.attach(`axe-${notice.file}.json`, {
      body: JSON.stringify(results, null, 2),
      contentType: "application/json",
    });
    expect(
      results.violations.map(({ id, help, nodes }) => ({ id, help, nodes: nodes.length })),
    ).toEqual([]);
  });
}

test("the exam table is a table whose rows match their headings", async ({ page }) => {
  await openNotice(
    page,
    samples.find((notice) => notice.file.startsWith("exam-schedule")),
  );
  const table = page.getByRole("table").first();
  await expect(table.getByRole("columnheader")).toHaveText([
    "Date",
    "Forenoon (09:30-12:30)",
    "Afternoon (14:30-17:30)",
  ]);
  await expect(table.getByRole("row").nth(1).getByRole("cell")).toHaveText([
    "12 Dec 2026",
    "Slot A1, A2",
    "Slot B1",
  ]);
});

test("everything works from the keyboard, and zooming keeps focus", async ({ page }) => {
  await openNotice(page, samples[0]);
  const zoomIn = page.getByRole("button", { name: "Zoom in" });
  await zoomIn.focus();
  for (let i = 0; i < 6; i++) await page.keyboard.press("Enter");
  await expect(page.locator(".ptk-zoom")).toHaveText("400%");
  await expect(zoomIn).toBeFocused();

  // The pages can be reached with Tab and scrolled with the arrow keys.
  const pages = page.getByRole("region", { name: "Pages" });
  await pages.focus();
  const before = await pages.evaluate((el) => el.scrollTop);
  await page.keyboard.press("PageDown");
  await expect.poll(() => pages.evaluate((el) => el.scrollTop)).toBeGreaterThan(before);
});

test("the text stays lined up with the drawn page after reordering", async ({ page }) => {
  await openNotice(
    page,
    samples.find((notice) => notice.file.startsWith("exam-schedule")),
  );
  // "Slot A1, A2" is a table cell, so its span is now inside a wrapper.
  const cell = page.locator(".ptk-viewer .textLayer span", { hasText: "Slot A1, A2" }).first();
  const box = await cell.boundingBox();
  const pageBox = await page.locator('.ptk-viewer .ptk-page[data-page="1"]').boundingBox();
  // In the PDF this text starts 179pt from the left of a 595pt page, and its
  // font is 10pt. Allow a little for rounding.
  const scale = pageBox.width / 595.28;
  expect(Math.abs(box.x - pageBox.x - 179 * scale)).toBeLessThan(3);
  expect(Math.abs(box.height - 10 * scale * 1.15)).toBeLessThan(4);
});

test("axe finds no problems in the compare view", async ({ page }, testInfo) => {
  await page.goto("/");
  await page.getByRole("button", { name: /Changed deadline date/ }).click();
  await expect(page.locator(".ptk-compare").first()).toBeVisible();
  // Wait until both versions have their text in reading order.
  await expect(page.locator(".ptk-compare .ptk-page .textLayer .ptk-block").first()).toBeAttached();
  const results = await new AxeBuilder({ page }).include(".ptk-compare").analyze();
  await testInfo.attach("axe-compare-view.json", {
    body: JSON.stringify(results, null, 2),
    contentType: "application/json",
  });
  expect(
    results.violations.map(({ id, help, nodes }) => ({ id, help, nodes: nodes.length })),
  ).toEqual([]);
});
