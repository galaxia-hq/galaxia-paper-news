// Paper news' browser tests, as an app's own repository runs them (application_layer/testing/README.md): a dashboard of
// an installed Galaxia, on its test home, with this folder installed as an app and no other (`serve --app .`), and
// Galaxia's Playwright helpers linked in at e2e/galaxia (`e2e_path --link`). GALAXIA_PYTHON: the Python Galaxia is
// installed in (default python3); GALAXIA_E2E_PORT: the dashboard's port. arXiv is the tests' own: the pages in
// e2e/arxiv.json (PAPER_NEWS_ARXIV, which its backend reads: feed.canned), the day the tests run, Thursday 1 October
// 2026 -- the dashboard's clock, which its process keeps too.
import { defineConfig, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import path from "node:path";

const PYTHON = process.env.GALAXIA_PYTHON || "python3";
const PORT = Number(process.env.GALAXIA_E2E_PORT || 47931);
process.env.PAPER_NEWS_ARXIV = path.join(import.meta.dirname, "e2e", "arxiv.json"); // (the dashboard's, its app's)
execFileSync(PYTHON, ["-m", "application_layer.testing.e2e_path", "--link", "e2e/galaxia"]);

const USE = {
  baseURL: `http://127.0.0.1:${PORT}`,
  viewport: { width: 1300, height: 900 },
  locale: "en-US",
  timezoneId: "UTC",
  trace: "retain-on-failure" as const,
};

export default defineConfig({
  testDir: "e2e",
  workers: 1, // one dashboard, one home
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        ...USE,
        channel: process.env.PW_CHANNEL || undefined,
      },
    },
    { name: "firefox", use: { ...devices["Desktop Firefox"], ...USE } },
    { name: "webkit", use: { ...devices["Desktop Safari"], ...USE } },
  ],
  webServer: {
    command: `${PYTHON} -m application_layer.testing.serve --app . --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/home`,
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
