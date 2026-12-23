import { defineConfig, devices } from "@playwright/test";

const fixturePort = process.env.SLACK_APP_FIXTURE_PORT ?? "3917";
const gatewayPort = process.env.SLACK_APP_GATEWAY_PORT ?? "3918";
const frontendPort = process.env.E2E_FRONTEND_PORT ?? "3919";
const baseURL = `http://127.0.0.1:${frontendPort}`;

/**
 * The provider's Slack app: the whole Gateway behind the whole frontend, with
 * real sessions. Only Slack and the sign-in service are stand-ins, in the
 * process that also starts one Gateway after another for the tests.
 */
export default defineConfig({
  testDir: "./tests/e2e-slack-app",
  forbidOnly: !!process.env.CI,
  workers: 1,
  // One after another all the same; this lets a job take half of a file.
  fullyParallel: true,
  timeout: 150_000,
  use: { baseURL, actionTimeout: 20_000, ...devices["Desktop Chrome"] },
  webServer: [
    {
      cwd: "../backend",
      command: "uv run --no-sync python -m support.slack_app_gateway",
      env: {
        PYTHONPATH: "tests:.:packages/harness:packages/extension-api",
        SLACK_APP_FIXTURE_PORT: fixturePort,
        SLACK_APP_GATEWAY_PORT: gatewayPort,
      },
      url: `http://127.0.0.1:${fixturePort}/fixture`,
      timeout: 90_000,
      reuseExistingServer: !process.env.CI,
    },
    {
      // Not the dev server: there React starts every page twice, and the second
      // start throws away what came of a sign-in, which is told only once.
      command: `./node_modules/.bin/next build && ./node_modules/.bin/next start --hostname 127.0.0.1 --port ${frontendPort}`,
      env: {
        SKIP_ENV_VALIDATION: "1",
        DEER_FLOW_AUTH_DISABLED: "0",
        BETTER_AUTH_SECRET: "made-up-frontend-secret",
        DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: `http://127.0.0.1:${gatewayPort}`,
      },
      url: `${baseURL}/login`,
      timeout: 300_000,
      reuseExistingServer: !process.env.CI,
    },
  ],
});
