import { defineConfig, devices } from "@playwright/test";

const apiPort = process.env.E2E_API_PORT ?? process.env.VITE_API_PORT ?? "8001";
const webPort = process.env.E2E_WEB_PORT ?? "5174";
const baseURL = process.env.E2E_BASE_URL ?? `http://127.0.0.1:${webPort}`;
const useExternal = process.env.E2E_EXTERNAL_SERVER === "1";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        permissions: ["microphone"],
        launchOptions: {
          args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
        },
      },
    },
  ],
  webServer: useExternal
    ? undefined
    : [
        {
          command: `uv run --package connect-api python ../api/scripts/e2e_server.py`,
          url: `http://127.0.0.1:${apiPort}/health`,
          reuseExistingServer: !process.env.CI,
          timeout: 60_000,
          env: {
            E2E_API_PORT: apiPort,
            E2E_USE_LIVE_DB: process.env.E2E_USE_LIVE_DB ?? "0",
            APP_ENV: "test",
            CORS_ORIGINS: `http://127.0.0.1:${webPort},http://localhost:${webPort}`,
            ...(process.env.MONGODB_URI ? { MONGODB_URI: process.env.MONGODB_URI } : {}),
            ...(process.env.REDIS_URL ? { REDIS_URL: process.env.REDIS_URL } : {}),
          },
        },
        {
          command: `corepack pnpm dev --host 127.0.0.1 --port ${webPort} --strictPort`,
          url: baseURL,
          reuseExistingServer: !process.env.CI,
          timeout: 60_000,
          env: {
            VITE_API_PORT: apiPort,
            VITE_PROXY_TARGET: `http://127.0.0.1:${apiPort}`,
            VITE_PROXY_WS_TARGET: `ws://127.0.0.1:${apiPort}`,
            VITE_API_URL: "",
            VITE_WS_URL: "",
          },
        },
      ],
});
