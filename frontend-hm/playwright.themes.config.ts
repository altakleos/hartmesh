import { defineConfig, devices } from "@playwright/test";

const port = process.env.E2E_FRONTEND_PORT ?? "3920";
const gatewayPort = process.env.E2E_PRODUCT_GATEWAY_PORT ?? "3921";
const baseURL = `http://127.0.0.1:${port}`;
const gateway = `http://127.0.0.1:${gatewayPort}`;

export default defineConfig({
  testDir: "./tests/e2e-themes",
  workers: process.env.CI ? 2 : 3,
  use: { baseURL, reducedMotion: "reduce" },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    {
      name: "chromium-phone",
      use: { ...devices["Pixel 5"], viewport: { width: 360, height: 640 } },
    },
    {
      name: "webkit-phone",
      use: { ...devices["iPhone SE"], viewport: { width: 360, height: 640 } },
    },
    {
      name: "webkit-desktop",
      use: { ...devices["Desktop Safari"] },
    },
  ],
  webServer:
    process.env.PLAYWRIGHT_SKIP_WEB_SERVER === "1"
      ? undefined
      : [
          {
            command: "node tests/fixtures/product-gateway.mjs",
            url: `${gateway}/api/v1/auth/product-identity`,
            env: {
              E2E_AUTH_GATEWAY_FIXTURE: "1",
              E2E_PRODUCT_GATEWAY_PORT: gatewayPort,
            },
          },
          {
            command: `./node_modules/.bin/next build && ./node_modules/.bin/next start --hostname 127.0.0.1 --port ${port}`,
            url: baseURL,
            timeout: 150_000,
            env: {
              SKIP_ENV_VALIDATION: "1",
              DEER_FLOW_AUTH_DISABLED: "0",
              DEER_FLOW_TRUSTED_ORIGINS: baseURL,
              DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: gateway,
              NEXT_DIST_DIR: ".next-hartmesh-themes-test",
            },
          },
        ],
});
