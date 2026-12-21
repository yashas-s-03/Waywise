import { defineConfig, devices } from "@playwright/test";

const STUB_TILE_PORT = process.env.STUB_TILE_PORT ?? "3443";
const STUB_TILE_URL = `https://127.0.0.1:${STUB_TILE_PORT}/{z}/{x}/{y}.png`;

/**
 * Local-only end-to-end test configuration. Not run in CI: it requires a
 * container runtime for the throwaway PostgreSQL test database, the API venv,
 * and an installed Playwright Chromium browser.
 *
 * Map tiles are served only by the local blank-PNG stub (`e2e/stub-tiles.mjs`);
 * no request ever reaches a real tile provider. Its throwaway self-signed
 * certificate is trusted by the test contexts via ignoreHTTPSErrors.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: {
    timeout: 15_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:3000",
    trace: "retain-on-failure",
    ignoreHTTPSErrors: true,
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: "bash ./e2e/start-api.sh",
      url: "http://127.0.0.1:8000/health",
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "node ./e2e/stub-tiles.mjs",
      url: `https://127.0.0.1:${STUB_TILE_PORT}/health`,
      ignoreHTTPSErrors: true,
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: "npm run build && npm run start -- -p 3000",
      url: "http://localhost:3000",
      reuseExistingServer: false,
      timeout: 180_000,
      env: {
        NEXT_PUBLIC_API_URL: "http://127.0.0.1:8000",
        NEXT_PUBLIC_TILE_URL: STUB_TILE_URL,
      },
    },
  ],
});
