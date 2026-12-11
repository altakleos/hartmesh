import { defineConfig, devices } from "@playwright/test";

const fixturePort = process.env.CONNECTION_FIXTURE_PORT ?? "3913";
const frontendPort = process.env.E2E_FRONTEND_PORT ?? "3914";
const baseURL = `http://127.0.0.1:${frontendPort}`;

const config = defineConfig({
  testDir: "./tests/e2e-service-connections",
  workers: 1,
  timeout: 90_000,
  use: { baseURL, ...devices["Desktop Chrome"] },
  webServer: [
    {
      cwd: "../backend",
      command: "uv run --no-sync python -m support.service_gateway",
      env: {
        PYTHONPATH: "tests:.:packages/harness",
        CONNECTION_FIXTURE_PORT: fixturePort,
        CONNECTION_FIXTURE_EXAMPLE: "1",
      },
      url: `http://127.0.0.1:${fixturePort}/fixture`,
      timeout: 90_000,
      reuseExistingServer: false,
    },
    {
      command: `./node_modules/.bin/next dev --webpack --hostname 127.0.0.1 --port ${frontendPort}`,
      env: {
        SKIP_ENV_VALIDATION: "1",
        DEER_FLOW_AUTH_DISABLED: "1",
        DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: `http://127.0.0.1:${fixturePort}`,
      },
      url: baseURL,
      timeout: 120_000,
      reuseExistingServer: false,
    },
  ],
});

if (
  process.env.CONNECTION_CANDIDATE_EVIDENCE ||
  process.env.PLAYWRIGHT_SKIP_WEB_SERVER === "1"
) {
  config.webServer = [];
}

export default config;
