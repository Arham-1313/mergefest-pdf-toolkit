import { defineConfig, devices } from "@playwright/test";

// Checks in a real browser, on the demo. Unit tests stay in vitest (test/);
// these are only in e2e/.
//
// - a11y: accessibility, on the demo's dev server with the sample notices,
//   what "Dim pages" looks like (dim.e2e.js), and the contents (contents.e2e.js).
// - dim-firefox / dim-webkit: "Dim pages" (dim.e2e.js) in Firefox and Safari's
//   engine, since browsers differ in how they apply SVG filters.
// - privacy: that nothing typed into a form leaves the browser. It runs on
//   the built demo, as an app would serve it: the dev server has its own
//   requests and a WebSocket for reloading, which aren't the viewer's.
const DEV_PORT = 5180;
const BUILT_PORT = 5182;
const dev = `http://127.0.0.1:${DEV_PORT}`;
const built = `http://127.0.0.1:${BUILT_PORT}`;

export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.js",
  timeout: 60_000,
  workers: 1,
  reporter: [["list"], ["html", { open: "never", outputFolder: "a11y-report" }]],
  projects: [
    {
      name: "a11y",
      testMatch: ["a11y.e2e.js", "dim.e2e.js", "contents.e2e.js"],
      use: { ...devices["Desktop Chrome"], baseURL: dev },
    },
    {
      name: "dim-firefox",
      testMatch: "dim.e2e.js",
      use: { ...devices["Desktop Firefox"], baseURL: dev },
    },
    {
      name: "dim-webkit",
      testMatch: "dim.e2e.js",
      use: { ...devices["Desktop Safari"], baseURL: dev },
    },
    {
      name: "privacy",
      testMatch: "privacy.e2e.js",
      use: { ...devices["Desktop Chrome"], baseURL: built },
    },
  ],
  webServer: [
    {
      command: `npx vite --config demo/vite.config.js --port ${DEV_PORT} --strictPort --host 127.0.0.1`,
      url: dev,
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `npm run build:demo && npx vite preview --config demo/vite.config.js --port ${BUILT_PORT} --strictPort --host 127.0.0.1`,
      url: built,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
    },
  ],
});
