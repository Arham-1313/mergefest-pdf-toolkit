import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PDFDocument } from "pdf-lib";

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

// The filter page 1 is painted with (dim.e2e.js checks what it looks like).
const pageFilter = (page) =>
  page.evaluate(() => {
    const canvas = document.querySelector('.ptk-viewer [data-page="1"] > canvas');
    return getComputedStyle(canvas).filter;
  });

test("axe finds no problems with the pages dimmed", async ({ page }, testInfo) => {
  await openNotice(page, samples[0]);
  const dim = page.getByRole("button", { name: "Dim pages" });
  await expect(dim).toHaveAttribute("aria-pressed", "false");
  expect(await pageFilter(page)).toBe("none");

  await dim.click();
  await expect(dim).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => pageFilter(page)).toMatch(/^url\("?#ptk-dim-pages-/);

  const results = await new AxeBuilder({ page }).include(".ptk-viewer").analyze();
  await testInfo.attach("axe-dimmed.json", {
    body: JSON.stringify(results, null, 2),
    contentType: "application/json",
  });
  expect(
    results.violations.map(({ id, help, nodes }) => ({ id, help, nodes: nodes.length })),
  ).toEqual([]);

  // The choice is remembered after a reload.
  await page.reload();
  await expect(page.getByRole("button", { name: "Dim pages" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("the whole toolbar fits on a 320px phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await openNotice(page, samples[0]);
  const toolbar = page.locator(".ptk-viewer .ptk-toolbar");
  await expect(toolbar.getByRole("button", { name: "Dim pages" })).toBeVisible();
  const { scrollWidth, clientWidth } = await toolbar.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
});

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

test("on a narrow screen the form footer is one short line that still says everything", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await openNotice(
    page,
    samples.find((notice) => notice.file === "sports-kit-loan-form.pdf"),
  );
  const footer = page.getByRole("group", { name: "What you fill in" });
  await expect(footer).toBeVisible();
  const fitsOneLine = async () => {
    const box = await footer.boundingBox();
    expect(box.height).toBeLessThanOrEqual(44);
    expect(await footer.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  };
  await fitsOneLine();
  // Short words on screen, the full sentence for screen readers.
  await expect(footer.getByText("Never sent anywhere", { exact: true })).toBeVisible();
  await expect(footer).toContainText("It's never sent anywhere.");

  const keep = footer.getByRole("checkbox", { name: "Don't keep on this computer" });
  const clear = footer.getByRole("button", { name: "Clear" });
  await expect(keep).toBeVisible();
  await expect(clear).toBeVisible();
  await keep.focus();
  await page.keyboard.press("Tab");
  await expect(clear).toBeFocused();

  // Asking before clearing also fits, with Cancel ready.
  await page.keyboard.press("Enter");
  await expect(footer.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expect(footer.getByRole("button", { name: "Clear" })).toBeVisible();
  await expect(footer).toContainText("Clear everything you've typed and added?");
  await fitsOneLine();
  const results = await new AxeBuilder({ page }).include(".ptk-form-footer").analyze();
  expect(results.violations.map(({ id }) => id)).toEqual([]);
  await page.keyboard.press("Enter");
  await expect(clear).toBeFocused();
});

// Every control's middle is at the same height, none sticks out, and there's
// room to spare for a font wider than the one used here: past the last
// control, plus what the title can give up by shrinking.
async function expectOneRow(page, width) {
  const toolbar = page.locator(".ptk-viewer .ptk-toolbar");
  await page.setViewportSize({ width, height: 640 });
  const { middles, outside, overflow, room } = await toolbar.evaluate((bar) => {
    const edges = bar.getBoundingClientRect();
    const shown = [...bar.querySelectorAll("button, a, input")]
      .map((control) => control.getBoundingClientRect())
      .filter((box) => box.width > 0 && box.height > 0);
    const title = bar.querySelector(".ptk-title");
    const titleStyle = title && getComputedStyle(title);
    const titleText = title
      ? title.clientWidth - parseFloat(titleStyle.paddingLeft) - parseFloat(titleStyle.paddingRight)
      : 0;
    return {
      middles: shown.map((box) => Math.round(box.top + box.height / 2)),
      outside: shown.filter((box) => box.left < edges.left || box.right > edges.right).length,
      overflow: bar.scrollWidth - bar.clientWidth,
      room: edges.right - Math.max(...shown.map((box) => box.right)) + Math.max(0, titleText),
    };
  });
  expect(Math.max(...middles) - Math.min(...middles), `${width}px`).toBeLessThanOrEqual(2);
  expect(outside, `${width}px`).toBe(0);
  expect(overflow, `${width}px`).toBeLessThanOrEqual(0);
  expect(room, `${width}px`).toBeGreaterThanOrEqual(12);
}

test("on a narrow screen the toolbar, with the page box and Fill in, is one row", async ({
  page,
}) => {
  const toolbar = page.locator(".ptk-viewer .ptk-toolbar");
  const oneRow = (width) => expectOneRow(page, width);
  // The narrowest phone, and just past each width where the toolbar changes.
  const widths = [320, 341, 381];

  // With the demo's own font, then the widest common sans-serif fonts, as a
  // runner with other fonts might use.
  for (const font of [null, 'Verdana, "DejaVu Sans", sans-serif']) {
    for (const file of ["tour-application-flat.pdf", "sports-kit-loan-form.pdf"]) {
      await page.setViewportSize({ width: 320, height: 640 });
      await openNotice(
        page,
        samples.find((notice) => notice.file === file),
      );
      const pageBox = toolbar.getByRole("textbox", { name: "Page" });
      await expect(pageBox).toBeVisible();
      if (font) {
        await page.addStyleTag({
          content: `.ptk-toolbar, .ptk-toolbar * { font-family: ${font} !important; }`,
        });
        await expect(pageBox).toHaveCSS("font-family", font);
      }
      const fillIn = toolbar.getByRole("button", { name: "Fill in" });
      await expect(fillIn).toBeVisible();
      if ((await fillIn.getAttribute("aria-pressed")) === "true") await fillIn.click();
      for (const width of widths) await oneRow(width);
      await fillIn.click();
      await expect(fillIn).toHaveAttribute("aria-pressed", "true");
      for (const width of widths) await oneRow(width);
    }
  }
});

test("from 375px an ordinary PDF's toolbar keeps Previous and Next, on one row", async ({
  page,
}) => {
  const toolbar = page.locator(".ptk-viewer .ptk-toolbar");
  const previous = toolbar.getByRole("button", { name: "Previous page" });
  const next = toolbar.getByRole("button", { name: "Next page" });
  // With the demo's own font, then the widest common sans-serif fonts.
  for (const font of [null, 'Verdana, "DejaVu Sans", sans-serif']) {
    await page.setViewportSize({ width: 320, height: 640 });
    await openNotice(
      page,
      samples.find((notice) => !notice.fillable),
    );
    const pageBox = toolbar.getByRole("textbox", { name: "Page" });
    await expect(pageBox).toBeVisible();
    await expect(toolbar.getByRole("button", { name: "Fill in" })).toHaveCount(0);
    if (font) {
      await page.addStyleTag({
        content: `.ptk-toolbar, .ptk-toolbar * { font-family: ${font} !important; }`,
      });
      await expect(pageBox).toHaveCSS("font-family", font);
    }
    // Narrower than that, they're left out: the page box still goes to any page.
    await page.setViewportSize({ width: 374, height: 640 });
    await expect(previous).toBeHidden();
    await expect(next).toBeHidden();
    // The narrowest width with them, just past 380px (where the toolbar's
    // gaps widen again), and a common phone.
    for (const width of [375, 381, 390]) {
      await expectOneRow(page, width);
      await expect(previous, `${width}px`).toBeVisible();
      await expect(next, `${width}px`).toBeVisible();
    }
  }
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

// The two sample forms, filled in with the mouse, from the keyboard and with
// taps on a phone: every field, and on the form without fields, a place to
// write on each page and a box to tick.

const sampleForm = (file) => samples.find((notice) => notice.file === file);
const FEE_HINT = "This form would work this out; type it yourself";

// Every field of the form with fields, in Tab order, and what goes in it. The
// name field is on both pages: what's typed on page 2 shows on page 1 too.
const FIELDS = [
  { role: "textbox", name: "Name", text: "Ravi" },
  { role: "textbox", name: "Department", text: "Civil Engineering" },
  // A radio group is one Tab stop, at its first button; the arrows choose.
  { role: "radio", name: "Programme: Postgraduate", tabStop: "Programme: Undergraduate" },
  { role: "combobox", name: "Kit", choose: "Cricket bat" },
  { role: "textbox", name: "Days, 1 to 7", text: "5" },
  // Read-only in the PDF, which works it out with a script the viewer never
  // runs, so it's typed in instead.
  {
    role: "textbox",
    name: "Total fee in rupees, worked out from the days",
    text: "50",
    hint: true,
  },
  { role: "checkbox", name: "I will return the kit within 7 days, as I received it" },
  { role: "textbox", name: "Address while on leave", text: "12 Ganga Bhawan" },
  { role: "textbox", name: "Date", text: "20/12/2026" },
  { role: "textbox", name: "Name", nth: 1, text: "Ravi Kumar" },
  { role: "textbox", name: "Kit returned on", text: "27/12/2026" },
];

const fieldOf = (page, { role, name, nth = 0 }) =>
  page.locator(".ptk-viewer").getByRole(role, { name, exact: true }).nth(nth);

// How many pixels inside a field are dark on the screen. Typed text is; the
// field's background isn't, and its edges, with the border, are left out.
async function inkIn(page, field) {
  await field.scrollIntoViewIfNeeded();
  const box = await field.boundingBox();
  const edge = Math.max(2, box.height * 0.15);
  const png = await page.screenshot({
    clip: {
      x: box.x + edge,
      y: box.y + edge,
      width: box.width - 2 * edge,
      height: box.height - 2 * edge,
    },
  });
  return page.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
    context.drawImage(bitmap, 0, 0);
    const { data } = context.getImageData(0, 0, bitmap.width, bitmap.height);
    let dark = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i] + data[i + 1] + data[i + 2] < 384) dark += 1;
    }
    return dark;
  }, png.toString("base64"));
}

// What the fee's hint covers: the page's words, other fields, or the page's
// edge, if it runs past it.
function hintCovers(page) {
  return page
    .locator(".ptk-viewer")
    .getByText(FEE_HINT)
    .evaluate((element) => {
      const box = element.getBoundingClientRect();
      const onPage = element.closest(".ptk-page");
      const own = element.closest("section");
      const meets = (other) => {
        const r = other.getBoundingClientRect();
        return (
          r.width > 0 &&
          r.height > 0 &&
          r.left < box.right &&
          r.right > box.left &&
          r.top < box.bottom &&
          r.bottom > box.top
        );
      };
      const found = [...onPage.querySelectorAll(".textLayer span, .ptk-fields section")]
        .filter((other) => other !== own && meets(other))
        .map((other) => other.textContent.trim() || other.dataset.annotationId);
      const edges = onPage.getBoundingClientRect();
      if (box.left < edges.left || box.right > edges.right) found.push("the page's edge");
      return found;
    });
}

// The fee's hint shows, and covers nothing.
async function expectHintClear(page) {
  await expect(page.locator(".ptk-viewer").getByText(FEE_HINT)).toBeVisible();
  await expect.poll(() => hintCovers(page)).toEqual([]);
}

// Fills in one field: clicked or tapped first, or, from the keyboard, the
// field Tab has just reached.
async function fillField(page, field, how) {
  const target = fieldOf(page, field);
  if (how === "mouse") await target.click();
  else if (how === "tap") await target.tap();
  else await expect(fieldOf(page, { ...field, name: field.tabStop ?? field.name })).toBeFocused();

  if (field.hint) await expectHintClear(page);
  if (field.text !== undefined) {
    await page.keyboard.press("ControlOrMeta+A");
    await page.keyboard.type(field.text);
  } else if (field.choose) {
    // Typing the start of an option picks it without opening the list.
    if (how === "keyboard") await page.keyboard.type(field.choose.slice(0, 2));
    else await target.selectOption(field.choose);
  } else if (how === "keyboard") {
    await page.keyboard.press(field.role === "radio" ? "ArrowRight" : "Space");
  }
  if (how === "keyboard") await page.keyboard.press("Tab");
}

async function fillEveryField(page, how) {
  await openNotice(page, sampleForm("sports-kit-loan-form.pdf"));
  if (how === "keyboard") {
    await page.getByRole("region", { name: "Pages" }).focus();
    await page.keyboard.press("Tab");
  }
  for (const field of FIELDS) await fillField(page, field, how);

  for (const field of FIELDS) {
    const target = fieldOf(page, field);
    if (field.name === "Name") await expect(target).toHaveValue("Ravi Kumar");
    else if (field.text !== undefined) await expect(target).toHaveValue(field.text);
    else if (field.choose) await expect(target).toHaveValue(field.choose);
    else await expect(target).toBeChecked();
  }

  // And what was typed shows on the screen: nothing drawn over a field hides
  // it, as the form's own picture of the fee field once did.
  await page.evaluate(() => document.activeElement?.blur());
  for (const field of FIELDS.filter(({ text }) => text !== undefined)) {
    await expect.poll(() => inkIn(page, fieldOf(page, field))).toBeGreaterThan(0);
  }
}

// Where something is on its page, as fractions of the page's width and height.
// A zoom, finished or still being previewed, leaves this as it was.
function placeOnPage(locator) {
  return locator.evaluate((element) => {
    const onPage = element.closest(".ptk-page").getBoundingClientRect();
    const box = element.getBoundingClientRect();
    return {
      x: (box.left - onPage.left) / onPage.width,
      y: (box.top - onPage.top) / onPage.height,
    };
  });
}

async function expectSamePlace(locator, before) {
  const after = await placeOnPage(locator);
  expect(after.x).toBeCloseTo(before.x, 2);
  expect(after.y).toBeCloseTo(before.y, 2);
}

// Touches as a phone sends them, through Chromium's DevTools protocol, which
// has more than one finger. Each finger is [x, y].
async function touches(page) {
  const client = await page.context().newCDPSession(page);
  const send = (type, fingers) =>
    client.send("Input.dispatchTouchEvent", {
      type,
      touchPoints: fingers.map(([x, y], id) => ({ x, y, id })),
    });
  return {
    down: (fingers) => send("touchStart", fingers),
    move: (fingers) => send("touchMove", fingers),
    up: () => send("touchEnd", []),
  };
}

// Two fingers moving apart around (x, y), from `gap` to `to` pixels.
// `during` runs while they're still on the screen.
async function pinch(page, { x, y }, gap, to, during) {
  const fingers = (apart) => [
    [x - apart / 2, y],
    [x + apart / 2, y],
  ];
  const screen = await touches(page);
  await screen.down(fingers(gap));
  for (let step = 1; step <= 5; step += 1) {
    await screen.move(fingers(gap + ((to - gap) * step) / 5));
  }
  await during?.();
  await screen.up();
}

const pageWidth = (page) =>
  page
    .locator('.ptk-viewer .ptk-page[data-page="1"]')
    .evaluate((element) => element.getBoundingClientRect().width);

// Runs a check as the page opens, then after each zoom out to the smallest and
// each zoom in to the largest.
async function atEveryZoom(page, check) {
  await check();
  for (const name of ["Zoom out", "Zoom in"]) {
    const zoom = page.getByRole("button", { name });
    while (await zoom.isEnabled()) {
      await zoom.click();
      await check();
    }
  }
}

// On the form without fields: text after a label on each page (page 2 is
// landscape, page 3 is stored sideways and turned upright), and a tick in
// the box before "Train".
const PLACES = [
  { page: 1, label: "Name of the student", text: "Ravi Kumar" },
  { page: 2, label: "Staying at", text: "Guest house" },
  { page: 3, label: "Name of the student", text: "Ravi Kumar" },
];

// Presses Tab (or Shift+Tab) until target has focus.
async function tabTo(page, target, back = false) {
  for (let i = 0; i < 30; i += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) return;
    await page.keyboard.press(back ? "Shift+Tab" : "Tab");
  }
  await expect(target).toBeFocused();
}

// A point on the page, beside the words given: dx pixels after them, or
// before them when dx is negative.
async function beside(pageElement, words, dx) {
  const label = pageElement.locator(".textLayer span", { hasText: words }).first();
  await label.evaluate((element) => element.scrollIntoView({ block: "center", inline: "center" }));
  const box = await label.boundingBox();
  return { x: dx > 0 ? box.x + box.width + dx : box.x + dx, y: box.y + box.height / 2 };
}

async function writeOnFlatForm(page, how) {
  await openNotice(page, sampleForm("tour-application-flat.pdf"));
  const viewer = page.locator(".ptk-viewer");
  const pageOf = (number) => viewer.locator(`.ptk-page[data-page="${number}"]`);
  const press = (target) => (how === "tap" ? target.tap() : target.click());
  const at = ({ x, y }) => (how === "tap" ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));

  const fillIn = viewer.getByRole("button", { name: "Fill in" });
  if (how === "keyboard") {
    await fillIn.focus();
    await page.keyboard.press("Enter");
  } else {
    await press(fillIn);
  }
  await expect(fillIn).toHaveAttribute("aria-pressed", "true");

  for (const place of PLACES) {
    const onPage = pageOf(place.page);
    if (how === "keyboard") {
      await tabTo(
        page,
        onPage.getByRole("group", { name: "Press Enter to add text to this page." }),
      );
      await page.keyboard.press("Enter");
    } else {
      await at(await beside(onPage, place.label, 12));
    }
    const text = onPage.getByRole("textbox", { name: `Text on page ${place.page}` });
    await expect(text).toBeFocused();
    await page.keyboard.type(place.text);
    await expect(text).toHaveValue(place.text);
    if (how === "keyboard") {
      // Added in the middle of the page; its handle moves it up the screen.
      await page.keyboard.press("Shift+Tab");
      const before = await text.boundingBox();
      await page.keyboard.press("Shift+ArrowUp");
      await expect.poll(async () => (await text.boundingBox()).y).toBeLessThan(before.y - 5);
    }
  }

  const tickTool = viewer.getByRole("button", { name: "Tick" });
  const tick = pageOf(1).getByRole("button", {
    name: "Tick. Drag it or use the arrow keys to move it.",
  });
  if (how === "keyboard") {
    await tabTo(page, tickTool, true);
    await page.keyboard.press("Enter");
    await tabTo(
      page,
      pageOf(1).getByRole("group", { name: "Press Enter to add a tick to this page." }),
    );
    await page.keyboard.press("Enter");
    await expect(tick).toBeFocused();
    const before = await tick.boundingBox();
    await page.keyboard.press("Shift+ArrowRight");
    await expect.poll(async () => (await tick.boundingBox()).x).toBeGreaterThan(before.x + 5);
  } else {
    await press(tickTool);
    await at(await beside(pageOf(1), "Train", -10));
    await expect(tick).toBeFocused();
  }
  await expect(viewer.locator(".ptk-added-text")).toHaveCount(3);
  await expect(viewer.locator(".ptk-added-tick")).toHaveCount(1);
}

test.describe("the sample forms", () => {
  test("every field takes the mouse, and the copy keeps the fee typed in", async ({ page }) => {
    await fillEveryField(page, "mouse");
    const feeField = FIELDS.find((field) => field.hint);
    const fee = fieldOf(page, feeField);
    await expect(fee).toHaveAccessibleDescription(FEE_HINT);
    // axe, with the hint showing.
    await fee.focus();
    await expect(page.getByText(FEE_HINT)).toBeVisible();
    const results = await new AxeBuilder({ page }).include(".ptk-viewer").analyze();
    expect(results.violations.map(({ id }) => id)).toEqual([]);

    const [saved] = await Promise.all([
      page.waitForEvent("download"),
      page.locator(".ptk-viewer").getByRole("button", { name: "Download" }).click(),
    ]);
    const form = (await PDFDocument.load(await readFile(await saved.path()))).getForm();
    expect(form.getTextField("total").getText()).toBe("50");
    expect(form.getTextField("total").isReadOnly()).toBe(false);
  });

  test("every field takes the keyboard", async ({ page }) => {
    await fillEveryField(page, "keyboard");
  });

  test("the form without fields takes text and ticks from the mouse on every page", async ({
    page,
  }) => {
    await writeOnFlatForm(page, "mouse");
  });

  test("the form without fields takes text and ticks from the keyboard on every page", async ({
    page,
  }) => {
    await writeOnFlatForm(page, "keyboard");
  });

  test("Ctrl+wheel zooms in Fill in mode without adding or moving anything", async ({ page }) => {
    await openNotice(page, sampleForm("tour-application-flat.pdf"));
    const viewer = page.locator(".ptk-viewer");
    const first = viewer.locator('.ptk-page[data-page="1"]');
    await viewer.getByRole("button", { name: "Fill in" }).click();
    const spot = await beside(first, "Name of the student", 12);
    await page.mouse.click(spot.x, spot.y);
    const text = first.getByRole("textbox", { name: "Text on page 1" });
    await page.keyboard.type("Ravi Kumar");
    const before = await placeOnPage(text);
    const width = await pageWidth(page);

    await page.mouse.move(spot.x + 120, spot.y + 120);
    await page.keyboard.down("Control");
    for (let i = 0; i < 3; i += 1) await page.mouse.wheel(0, -120);
    await page.keyboard.up("Control");

    await expect.poll(() => pageWidth(page)).toBeGreaterThan(width * 1.1);
    await expect(viewer.locator(".ptk-added-text")).toHaveCount(1);
    await expect(viewer.locator(".ptk-added-tick")).toHaveCount(0);
    await expect(text).toHaveValue("Ravi Kumar");
    await expectSamePlace(text, before);
  });

  test.describe("on a phone", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("every field takes a tap", async ({ page }) => {
      await fillEveryField(page, "tap");
    });

    test("the form without fields takes text and ticks from taps on every page", async ({
      page,
    }) => {
      await writeOnFlatForm(page, "tap");
    });

    test("a pinch in Fill in mode zooms without adding or moving anything, and one finger still drags", async ({
      page,
    }) => {
      await openNotice(page, sampleForm("tour-application-flat.pdf"));
      const viewer = page.locator(".ptk-viewer");
      const first = viewer.locator('.ptk-page[data-page="1"]');
      await viewer.getByRole("button", { name: "Fill in" }).tap();
      const spot = await beside(first, "Name of the student", 12);
      await page.touchscreen.tap(spot.x, spot.y);
      const text = first.getByRole("textbox", { name: "Text on page 1" });
      await page.keyboard.type("Ravi Kumar");
      const before = await placeOnPage(text);
      const width = await pageWidth(page);

      // On the page, away from the text.
      await pinch(page, { x: 195, y: spot.y + 160 }, 80, 200, async () => {
        await expectSamePlace(text, before);
      });

      await expect.poll(() => pageWidth(page)).toBeGreaterThan(width * 1.2);
      await expect(viewer.locator(".ptk-added-text")).toHaveCount(1);
      await expect(viewer.locator(".ptk-added-tick")).toHaveCount(0);
      await expect(text).toHaveValue("Ravi Kumar");
      await expectSamePlace(text, before);

      // One finger on the handle still moves the text.
      const handle = first.getByRole("button", { name: /^Move text/ });
      await handle.evaluate((element) => element.scrollIntoView({ block: "center" }));
      const grip = await handle.boundingBox();
      const from = [grip.x + grip.width / 2, grip.y + grip.height / 2];
      const screen = await touches(page);
      await screen.down([from]);
      for (let step = 1; step <= 4; step += 1) await screen.move([[from[0] + step * 10, from[1]]]);
      await screen.up();
      const moved = await placeOnPage(text);
      expect(moved.x).toBeGreaterThan(before.x + 0.02);
      expect(moved.y).toBeCloseTo(before.y, 2);
    });

    test("fields stay in place during and after a pinch, with what's typed in them", async ({
      page,
    }) => {
      await openNotice(page, sampleForm("sports-kit-loan-form.pdf"));
      const department = page.getByRole("textbox", { name: "Department" });
      await department.tap();
      await page.keyboard.type("Civil Engineering");
      await department.blur();
      const kit = page.getByRole("combobox", { name: "Kit" });
      const places = [await placeOnPage(department), await placeOnPage(kit)];
      const width = await pageWidth(page);
      const box = await kit.boundingBox();

      await pinch(page, { x: 195, y: box.y + 60 }, 80, 200, async () => {
        await expectSamePlace(department, places[0]);
        await expectSamePlace(kit, places[1]);
      });

      await expect.poll(() => pageWidth(page)).toBeGreaterThan(width * 1.2);
      await expectSamePlace(department, places[0]);
      await expectSamePlace(kit, places[1]);
      await expect(department).toHaveValue("Civil Engineering");
      await expect(kit).toHaveValue("Football");
    });

    test("the chosen kit and typed text fit in their fields at every zoom", async ({ page }) => {
      await openNotice(page, sampleForm("sports-kit-loan-form.pdf"));
      const kit = page.getByRole("combobox", { name: "Kit" });
      await expect(kit).toHaveValue("Football");
      const department = page.getByRole("textbox", { name: "Department" });
      await department.fill("Civil Engineering");
      await department.blur();
      // The room inside a field, less the height of a line of its text.
      const spare = (field) =>
        field.evaluate((element) => {
          const style = getComputedStyle(element);
          const context = document.createElement("canvas").getContext("2d");
          context.font = `${style.fontSize} ${style.fontFamily}`;
          const text = context.measureText(element.value);
          const room =
            element.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
          return room - (text.fontBoundingBoxAscent + text.fontBoundingBoxDescent);
        });
      await atEveryZoom(page, async () => {
        for (const field of [kit, department]) {
          await expect.poll(() => spare(field)).toBeGreaterThanOrEqual(0);
        }
      });
    });

    test("the fee's hint sits beside it, clear of the form, at every zoom", async ({ page }) => {
      await openNotice(page, sampleForm("sports-kit-loan-form.pdf"));
      const fee = fieldOf(
        page,
        FIELDS.find(({ hint }) => hint),
      );
      await atEveryZoom(page, async () => {
        await fee.focus();
        await expectHintClear(page);
      });
    });
  });
});
