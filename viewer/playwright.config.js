import { defineConfig, devices } from "@playwright/test";

// Accessibility checks in a real browser, on the demo with the sample
// notices. Unit tests stay in vitest (test/); these are only in e2e/.
const PORT = 5180;

export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.js",
  timeout: 60_000,
  reporter: [["list"], ["html", { open: "never", outputFolder: "a11y-report" }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    ...devices["Desktop Chrome"],
  },
  webServer: {
    command: `npx vite --config demo/vite.config.js --port ${PORT} --strictPort --host 127.0.0.1`,
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: !process.env.CI,
  },
});
