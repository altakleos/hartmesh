import { defineConfig, devices } from "@playwright/test";

const port = process.env.MODEL_FIXTURE_PORT ?? "3923";
const ui = process.env.E2E_FRONTEND_PORT ?? "3924";
const gateway = "http://127.0.0.1:" + port;
const baseURL = "http://127.0.0.1:" + ui;

export default defineConfig({
  testDir: "./tests/e2e-company-keys",
  workers: 1,
  timeout: 90000,
  use: { baseURL, ...devices["Desktop Chrome"] },
  webServer: [
    {
      cwd: "../backend",
      command:
        "uv run --offline --no-sync python -m support.company_key_gateway",
      env: { PYTHONPATH: "tests:.:packages/harness", MODEL_FIXTURE_PORT: port },
      url: gateway + "/fixture",
      timeout: 90000,
      reuseExistingServer: false,
    },
    {
      command: `./node_modules/.bin/next dev --webpack --hostname 127.0.0.1 --port ${ui}`,
      env: {
        NEXT_TELEMETRY_DISABLED: "1",
        SKIP_ENV_VALIDATION: "1",
        DEER_FLOW_AUTH_DISABLED: "0",
        DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: gateway,
      },
      url: baseURL,
      timeout: 120000,
      reuseExistingServer: false,
    },
  ],
});
