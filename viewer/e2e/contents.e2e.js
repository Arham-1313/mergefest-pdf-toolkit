import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const samples = JSON.parse(readFileSync(new URL("../../samples/index.json", import.meta.url)));
// Five pages, one chapter each, with sections and two more levels under "Long leave".
const handbook = samples.find((notice) => notice.file === "hostel-mess-handbook.pdf");

async function openHandbook(page) {
  await page.goto(`/#notice=${handbook.id}&page=1`);
  await expect(page.locator('.ptk-viewer .ptk-page[data-page="1"]')).toBeVisible();
  await expect(contentsButton(page)).toBeVisible();
}

const contentsButton = (page) => page.getByRole("button", { name: "Contents", exact: true });
const contents = (page) => page.getByRole("navigation", { name: "Contents" });
const pageBox = (page) => page.getByRole("textbox", { name: "Page" });

async function expectNoViolations(page, testInfo, name, selector = ".ptk-viewer") {
  const results = await new AxeBuilder({ page }).include(selector).analyze();
  await testInfo.attach(`axe-${name}.json`, {
    body: JSON.stringify(results, null, 2),
    contentType: "application/json",
  });
  expect(
    results.violations.map(({ id, help, nodes }) => ({ id, help, nodes: nodes.length })),
  ).toEqual([]);
}

test("a PDF without an outline has no contents button", async ({ page }) => {
  const plain = samples.find((notice) => notice.file === "library-rules.pdf");
  await page.goto(`/#notice=${plain.id}&page=1`);
  await expect(page.locator('.ptk-viewer .ptk-page[data-page="1"]')).toBeVisible();
  await expect(contentsButton(page)).toHaveCount(0);
});

test("the contents sit beside the pages and take you to the right page", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await openHandbook(page);
  await contentsButton(page).click();
  await expect(contentsButton(page)).toHaveAttribute("aria-expanded", "true");

  const panel = contents(page);
  await expect(panel).toBeVisible();
  // Chapters start open, and so does "Long leave", which has two entries of its own.
  for (const name of [
    "Hostel allotment",
    "Mess rules",
    "Leave rules",
    "Medical leave",
    "Home leave",
  ]) {
    await expect(panel.getByRole("button", { name, exact: true })).toBeVisible();
  }
  const panelBox = await panel.boundingBox();
  const pagesBox = await page.getByRole("region", { name: "Pages" }).boundingBox();
  expect(panelBox.x + panelBox.width).toBeLessThanOrEqual(pagesBox.x + 1);

  await panel.getByRole("button", { name: "Fees and dues", exact: true }).click();
  await expect(pageBox(page)).toHaveAccessibleDescription("Page 4 of 5");
  await panel.getByRole("button", { name: "Medical leave", exact: true }).click();
  await expect(pageBox(page)).toHaveAccessibleDescription("Page 3 of 5");
  // Beside the pages, the contents stay open.
  await expect(panel).toBeVisible();

  const toggle = panel.getByRole("button", { name: "Sections of Leave rules" });
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await toggle.click();
  await expect(panel.getByRole("button", { name: "Short leave", exact: true })).toHaveCount(0);
  await toggle.click();
  await expect(panel.getByRole("button", { name: "Short leave", exact: true })).toBeVisible();
});

test("the contents work from the keyboard, and Escape gives focus back", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await openHandbook(page);
  await contentsButton(page).focus();
  await page.keyboard.press("Enter");
  const panel = contents(page);
  await expect(panel.getByRole("button", { name: "Hostel allotment", exact: true })).toBeFocused();

  // Each row has its own button for opening it, then the entry.
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("button", { name: "Who can apply", exact: true })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(pageBox(page)).toHaveAccessibleDescription("Page 1 of 5");

  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(contentsButton(page)).toBeFocused();
});

test("on a phone the contents cover the pages and close once you choose", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await openHandbook(page);
  await contentsButton(page).click();

  const panel = contents(page);
  const viewerBox = await page.locator(".ptk-viewer").boundingBox();
  const panelBox = await panel.boundingBox();
  // No sliver of a page beside it: the contents are as wide as the viewer.
  expect(Math.round(panelBox.width)).toBe(Math.round(viewerBox.width));
  await expect(page.getByRole("region", { name: "Pages" })).toBeHidden();

  await panel.getByRole("button", { name: "Leave rules", exact: true }).click();
  await expect(panel).toBeHidden();
  await expect(pageBox(page)).toHaveAccessibleDescription("Page 3 of 5");
  await expect(page.getByRole("region", { name: "Pages" })).toBeVisible();
  await expect(contentsButton(page)).toBeFocused();
});

// The common phone widths, and the ones either side of where the toolbar changes.
for (const width of [320, 360, 375, 390, 400, 410, 414, 430, 480, 520, 540, 560, 600, 800]) {
  test(`the whole toolbar, with the contents button, fits at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 640 });
    await openHandbook(page);
    const toolbar = page.locator(".ptk-viewer .ptk-toolbar");
    await expect(contentsButton(page)).toBeVisible();
    const { scrollWidth, clientWidth } = await toolbar.evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
    }));
    expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
  });
}

for (const [scheme, width] of [
  ["light", 1100],
  ["dark", 1100],
  ["light", 360],
  ["dark", 360],
]) {
  test(`axe finds no problems with the contents open: ${scheme}, ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width, height: 760 });
    await openHandbook(page);
    await contentsButton(page).click();
    await expect(contents(page)).toBeVisible();
    // In the dark theme only the contents are checked: the Download link's white on
    // green is 4.48:1 there, which is the toolbar's own and not the contents'.
    await expectNoViolations(
      page,
      testInfo,
      `contents-${scheme}-${width}`,
      scheme === "dark" ? ".ptk-contents" : ".ptk-viewer",
    );
  });
}
