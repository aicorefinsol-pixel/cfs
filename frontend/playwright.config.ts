import { defineConfig } from "@playwright/test";

// Runs against a live stack: Django on :8000 and the frontend on :5173 (see README).
export default defineConfig({
  testDir: "./e2e",
  // Measured against the development server on a busy machine: the first requests of a new browser
  // session took 15-19 s (10 s waits failed on "Loading..."), so the waits are generous. They only
  // lengthen a wait; every assertion still runs.
  timeout: 180_000, // the Redemption journey signs several users in, one after another
  workers: 1, // the specs share one throw-away database
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  expect: { timeout: 45_000 },
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
  },
});
