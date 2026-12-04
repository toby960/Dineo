import { defineConfig, devices } from "@playwright/test";

/**
 * E2E runs against a real API and web app (default :8000 / :3000).
 * Start both first (make api / make web) and seed the demo tenant, or set E2E_BASE_URL.
 * UI_SHOTS_DIR=<dir> also saves full-page screenshots of every screen (screens.spec.ts).
 *
 * Projects: "desktop" (Chrome 1280×720) and "mobile" (Pixel 7). Guest screens are
 * mobile-first; every spec runs on both unless it is desktop-only (journey).
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] }, testIgnore: /journey\.spec\.ts/ },
  ],
});
