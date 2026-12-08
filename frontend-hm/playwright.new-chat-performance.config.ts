import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://localhost:3000";
const gatewayPort = process.env.E2E_PRODUCT_GATEWAY_PORT ?? "3019";
const gateway = `http://127.0.0.1:${gatewayPort}`;

export default defineConfig({
  testDir: "./tests/e2e-new-chat-performance",
  workers: 1,
  retries: 0,
  timeout: 100_000,
  use: {
    ...devices["Pixel 5"],
    viewport: { width: 360, height: 640 },
    browserName: "chromium",
    baseURL,
    locale: "en-US",
  },
  webServer:
    process.env.PLAYWRIGHT_SKIP_WEB_SERVER === "1"
      ? undefined
      : [
          {
            command: "node tests/fixtures/product-gateway.mjs",
            url: `${gateway}/api/v1/auth/product-identity`,
            env: { E2E_PRODUCT_GATEWAY_PORT: gatewayPort },
          },
          {
            command: "pnpm exec next build && pnpm exec next start",
            url: baseURL,
            timeout: 180_000,
            env: {
              SKIP_ENV_VALIDATION: "1",
              DEER_FLOW_AUTH_DISABLED: "1",
              DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: gateway,
            },
          },
        ],
});
