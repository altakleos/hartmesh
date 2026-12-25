import { defineConfig, devices } from "@playwright/test";

const fixturePort = process.env.CONNECTION_FIXTURE_PORT ?? "3913";
const providerAppPort = process.env.PROVIDER_APP_FIXTURE_PORT ?? "3915";
const choicePort = process.env.SERVICE_CHOICE_FIXTURE_PORT ?? "3916";
const frontendPort = process.env.E2E_FRONTEND_PORT ?? "3914";
const baseURL = `http://127.0.0.1:${frontendPort}`;

const config = defineConfig({
  testDir: "./tests/e2e-service-connections",
  workers: 1,
  // One after another all the same; this lets a job take half of a file. Every
  // test starts its own company or takes its connection away again.
  fullyParallel: true,
  timeout: 90_000,
  use: { baseURL, ...devices["Desktop Chrome"] },
  webServer: [
    {
      cwd: "../backend",
      command: "uv run --no-sync python -m support.service_gateway",
      env: {
        PYTHONPATH: "tests:.:packages/harness",
        CONNECTION_FIXTURE_PORT: fixturePort,
      },
      url: `http://127.0.0.1:${fixturePort}/fixture`,
      timeout: 90_000,
      reuseExistingServer: false,
    },
    {
      // A process of its own: an installation has one list of connections.
      cwd: "../backend",
      command: "uv run --no-sync python -m support.provider_app_gateway",
      env: {
        PYTHONPATH: "tests:.:packages/harness",
        PROVIDER_APP_FIXTURE_PORT: providerAppPort,
      },
      url: `http://127.0.0.1:${providerAppPort}/fixture`,
      timeout: 90_000,
      reuseExistingServer: false,
    },
    {
      // The routes of a synth, with what is not opened yet.
      cwd: "../backend",
      command:
        "uv run --no-sync python -m pytest -q -p no:cacheprovider tests/support/service_choice_gateway.py",
      env: {
        PYTHONPATH: "tests:.:packages/harness",
        SERVICE_CHOICE_FIXTURE_PORT: choicePort,
      },
      url: `http://127.0.0.1:${choicePort}/health`,
      timeout: 90_000,
      reuseExistingServer: false,
    },
    {
      // Built, as customers get it. A page from the development server takes no
      // input until its reload socket has sent it data.
      command: `./node_modules/.bin/next build && ./node_modules/.bin/next start --hostname 127.0.0.1 --port ${frontendPort}`,
      env: {
        SKIP_ENV_VALIDATION: "1",
        DEER_FLOW_AUTH_DISABLED: "1",
        DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: `http://127.0.0.1:${fixturePort}`,
      },
      url: baseURL,
      timeout: 300_000,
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
