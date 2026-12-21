import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";
import { PDFDocument, StandardFonts } from "pdf-lib";

// Nothing typed into a form may leave the browser. Each test types a marker
// into every field and an added text box, on the built demo, and records
// everything the page asks the network for.
//
// The markers have an ASCII part that's easy to find however it's sent, and
// Hindi that needs HarfBuzz and the Hindi font to be loaded.
const MARKER = "ZZTEST-9988-क्ष";
const OTHER_MARKER = "ZZTEST-1177-ज्ञ";

// The demo's sample form with fields, whose PDF is swapped for the made-up
// form below (it's opened fillable).
const NOTICE = { id: 8, file: "/sports-kit-loan-form.pdf" };

// What the page may ask for while it loads: the demo and its notices, the
// viewer's code and styles, the PDF.js worker, and the PDFs.
const PAGE_FILES = [
  /^\/$/,
  /^\/assets\/[\w.-]+\.(js|mjs|css)$/,
  /^\/index\.json$/,
  /^\/compare\/manifest\.json$/,
  /^\/api\/pdf\/documents\/$/,
  /^\/[\w-]+\.pdf$/,
];
// What it may ask for once the form is open: the rest of the form code,
// pdf-lib (in the save chunk) when downloading, and the Hindi files.
const FORM_FILES = [
  /^\/assets\/(forms|save|mixedText|shaper|hindi|rolldown-runtime)-[\w-]+\.js$/,
  /^\/hindi\/harfbuzz\.wasm$/,
  /^\/hindi\/NotoSansDevanagari-Regular\.ttf$/,
];

// A made-up form: text fields (one already filled in by the file), a check
// box, a radio group, a dropdown, and room to add text.
async function makeForm() {
  const doc = await PDFDocument.create();
  const font = await doc.embedFont(StandardFonts.Helvetica);
  const page = doc.addPage([595, 842]);
  const label = (text, y) => page.drawText(text, { x: 50, y, size: 11, font });
  page.drawText("Made-up room request (privacy test)", { x: 50, y: 790, size: 16, font });
  const form = doc.getForm();

  label("Name", 724);
  form.createTextField("name").addToPage(page, { x: 160, y: 716, width: 300, height: 24 });
  label("Address", 676);
  const address = form.createTextField("address");
  address.enableMultiline();
  address.addToPage(page, { x: 160, y: 620, width: 300, height: 64 });
  label("Course", 584);
  const course = form.createTextField("course");
  course.setText("B.Tech");
  course.addToPage(page, { x: 160, y: 576, width: 300, height: 24 });
  label("I agree", 544);
  form.createCheckBox("agree").addToPage(page, { x: 160, y: 540, width: 16, height: 16 });
  label("Year", 504);
  const year = form.createRadioGroup("year");
  year.addOptionToPage("first", page, { x: 160, y: 500, width: 16, height: 16 });
  year.addOptionToPage("second", page, { x: 220, y: 500, width: 16, height: 16 });
  label("Block", 464);
  const block = form.createDropdown("block");
  block.addOptions(["Block A", "Block B", "Block C"]);
  block.addToPage(page, { x: 160, y: 456, width: 160, height: 24 });
  label("Anything else (write below)", 400);
  return doc.save();
}

let formBytes;
test.beforeAll(async () => {
  formBytes = Buffer.from(await makeForm());
});

// Swaps in the form, answers the demo's backend as if it isn't running, and
// records requests, WebSockets, beacons, event streams and the console.
async function watch(context) {
  const record = { requests: [], sockets: [], console: [], errors: [] };
  await context.addInitScript(() => {
    const calls = [];
    Object.defineProperty(window, "__networkCalls", { value: calls });
    if (navigator.sendBeacon) {
      const send = navigator.sendBeacon.bind(navigator);
      navigator.sendBeacon = (...args) => {
        calls.push("sendBeacon");
        return send(...args);
      };
    }
    for (const name of ["WebSocket", "EventSource"]) {
      const Original = window[name];
      if (!Original) continue;
      window[name] = new Proxy(Original, {
        construct(target, args) {
          calls.push(name);
          return Reflect.construct(target, args);
        },
      });
    }
  });
  await context.route("**/api/**", (route) => route.fulfill({ status: 404, body: "" }));
  await context.route(`**${NOTICE.file}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/pdf", body: formBytes }),
  );
  context.on("request", (request) => record.requests.push(request));
  const page = await context.newPage();
  page.on("websocket", (socket) => record.sockets.push(socket.url()));
  page.on("console", (message) => record.console.push(message.text()));
  page.on("pageerror", (error) => record.errors.push(String(error)));
  return { page, record };
}

function viewer(page) {
  return page.locator("main .ptk-viewer");
}

function textFields(page) {
  return viewer(page).locator(".ptk-fields :is(input[type='text'], textarea)");
}

async function openForm(page) {
  await page.goto(`/#notice=${NOTICE.id}&page=1`);
  await expect(viewer(page).locator(".ptk-fields [name='name']")).toBeVisible();
  await page.waitForLoadState("networkidle");
}

// What the page's script saw, read before it goes.
async function networkCalls(page) {
  return page.evaluate(() => [...window.__networkCalls]);
}

// Types marker into every text field and an added text box, and changes the
// check box, radio buttons and dropdown.
async function fillIn(page, marker) {
  const fields = textFields(page);
  await expect(fields).toHaveCount(3);
  for (const field of await fields.all()) {
    await field.click();
    await field.fill("");
    await field.pressSequentially(marker);
  }
  const layer = viewer(page).locator(".ptk-fields");
  await layer.locator("[name='agree']").check();
  await layer.locator("[name='year']").nth(1).check();
  await layer.locator("[name='block']").selectOption("Block B");

  await viewer(page).getByRole("button", { name: "Fill in" }).click();
  const fillLayer = viewer(page).locator('.ptk-page[data-page="1"] .ptk-fill-layer');
  // In the empty space right of the fields, near the top so it's on screen.
  const box = await fillLayer.boundingBox();
  await fillLayer.click({ position: { x: box.width * 0.83, y: box.height * 0.1 } });
  await page.keyboard.type(marker);
  await viewer(page).getByRole("button", { name: "Tick" }).click();
  await fillLayer.click({ position: { x: box.width * 0.83, y: box.height * 0.2 } });
  await viewer(page).getByRole("button", { name: "Fill in" }).click();
}

// Saves a filled-in copy, and reads its fields back.
async function download(page) {
  const [saved] = await Promise.all([
    page.waitForEvent("download"),
    viewer(page).getByRole("button", { name: "Download" }).click(),
  ]);
  const doc = await PDFDocument.load(await readFile(await saved.path()));
  const form = doc.getForm();
  return {
    name: form.getTextField("name").getText(),
    address: form.getTextField("address").getText(),
    course: form.getTextField("course").getText(),
    agree: form.getCheckBox("agree").isChecked(),
    year: form.getRadioGroup("year").getSelected(),
    block: form.getDropdown("block").getSelected(),
  };
}

const path = (request) => new URL(request.url()).pathname;

// Every way the marker could be written in a URL or header.
function markerForms(marker) {
  const ascii = marker.slice(0, marker.lastIndexOf("-"));
  return [
    marker,
    ascii,
    ascii.toLowerCase(),
    encodeURIComponent(marker),
    Buffer.from(ascii).toString("base64").slice(0, 12),
    Buffer.from(marker).toString("base64").slice(0, 12),
  ];
}

// The checks every fill must pass. Returns the requests, as "METHOD path".
async function expectNothingSent(record, marker, origin) {
  const forms = markerForms(marker);
  const seen = [];
  for (const request of record.requests) {
    const url = new URL(request.url());
    const headers = JSON.stringify(await request.allHeaders().catch(() => request.headers()));
    seen.push(`${request.method()} ${url.pathname}`);
    expect(request.method(), request.url()).toBe("GET");
    expect(url.origin, request.url()).toBe(origin);
    expect(request.postDataBuffer(), request.url()).toBeNull();
    for (const form of forms) {
      expect(decodeURIComponent(request.url()), request.url()).not.toContain(form);
      expect(request.url(), request.url()).not.toContain(form);
      expect(headers, request.url()).not.toContain(form);
    }
  }
  expect(record.sockets).toEqual([]);
  expect(record.errors).toEqual([]);
  for (const line of record.console) for (const form of forms) expect(line).not.toContain(form);
  return seen.sort();
}

function expectKnown(requests, allowed) {
  const unknown = requests.map(path).filter((p) => !allowed.some((pattern) => pattern.test(p)));
  expect(unknown).toEqual([]);
}

// Fills the form in with marker in a new browser context, downloads a copy,
// reloads, and checks that nothing left the browser.
async function fillAndCheck(browser, baseURL, marker) {
  const context = await browser.newContext({ baseURL, acceptDownloads: true });
  const { page, record } = await watch(context);
  await openForm(page);
  expectKnown(record.requests, [...PAGE_FILES, ...FORM_FILES]);
  const loaded = record.requests.length;

  await fillIn(page, marker);
  const copy = await download(page);
  expect(copy).toEqual({
    name: marker,
    address: marker,
    course: marker,
    agree: true,
    year: "second",
    block: ["Block B"],
  });
  const calls = await networkCalls(page);
  // Typing, adding text and downloading only fetch the form's own files.
  expectKnown(record.requests.slice(loaded), FORM_FILES);

  // A reload brings it all back, from this tab's sessionStorage only.
  await page.reload();
  await expect(viewer(page).locator(".ptk-fields [name='name']")).toHaveValue(marker);
  await page.waitForLoadState("networkidle");
  for (const field of await textFields(page).all()) await expect(field).toHaveValue(marker);
  await expect(viewer(page).locator(".ptk-added-view")).toHaveText(marker);
  await expect(viewer(page).locator(".ptk-fields [name='agree']")).toBeChecked();
  const kept = await page.evaluate(() => ({
    session: JSON.stringify({ ...sessionStorage }),
    local: JSON.stringify({ ...localStorage }),
    cookies: document.cookie,
  }));
  expect(kept.session).toContain(marker);
  expect(kept.local).not.toContain(marker);
  expect(kept.cookies).not.toContain(marker);
  calls.push(...(await networkCalls(page)));
  expect(calls).toEqual([]);

  const requests = await expectNothingSent(record, marker, new URL(baseURL).origin);
  expectKnown(record.requests, [...PAGE_FILES, ...FORM_FILES]);
  await context.close();
  return requests;
}

test("nothing typed into a form is sent anywhere, and two fills ask for the same files", async ({
  browser,
  baseURL,
}) => {
  test.setTimeout(120_000);
  const first = await fillAndCheck(browser, baseURL, MARKER);
  const second = await fillAndCheck(browser, baseURL, OTHER_MARKER);
  expect(second).toEqual(first);
  // The form's own files were fetched, so the checks above saw them.
  for (const file of ["/hindi/harfbuzz.wasm", "/hindi/NotoSansDevanagari-Regular.ttf"])
    expect(first).toContain(`GET ${file}`);
  expect(first.some((request) => /^GET \/assets\/save-/.test(request))).toBe(true);
});

test("Don't keep on this computer keeps nothing past a reload", async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL });
  const { page, record } = await watch(context);
  await openForm(page);
  await viewer(page).getByRole("checkbox", { name: "Don't keep on this computer" }).check();
  await fillIn(page, MARKER);
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage }))).not.toContain(MARKER);

  await page.reload();
  await expect(viewer(page).locator(".ptk-fields [name='course']")).toHaveValue("B.Tech");
  await expect(viewer(page).locator(".ptk-fields [name='name']")).toHaveValue("");
  await expect(viewer(page).locator(".ptk-added")).toHaveCount(0);
  await expect(
    viewer(page).getByRole("checkbox", { name: "Don't keep on this computer" }),
  ).toBeChecked();
  expect(await networkCalls(page)).toEqual([]);
  await expectNothingSent(record, MARKER, new URL(baseURL).origin);
  await context.close();
});

test("Clear puts the file's own values back, here and after a reload", async ({
  browser,
  baseURL,
}) => {
  const context = await browser.newContext({ baseURL });
  const { page, record } = await watch(context);
  await openForm(page);
  const layer = viewer(page).locator(".ptk-fields");
  // PDF.js draws check boxes and radio buttons on canvases inside the fields.
  const drawings = layer.locator("canvas");
  const drawn = await drawings.count();
  expect(drawn).toBeGreaterThan(0);
  await fillIn(page, MARKER);

  await viewer(page).getByRole("button", { name: "Clear" }).click();
  await viewer(page).getByRole("button", { name: "Clear" }).click();

  await expect(layer.locator("[name='course']")).toHaveValue("B.Tech");
  await expect(layer.locator("[name='name']")).toHaveValue("");
  await expect(layer.locator("[name='agree']")).not.toBeChecked();
  await expect(viewer(page).locator(".ptk-added")).toHaveCount(0);
  await expect(drawings).toHaveCount(drawn);
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage }))).not.toContain(MARKER);

  await page.reload();
  await expect(layer.locator("[name='course']")).toHaveValue("B.Tech");
  await expect(layer.locator("[name='name']")).toHaveValue("");
  await expectNothingSent(record, MARKER, new URL(baseURL).origin);
  await context.close();
});
