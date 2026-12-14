import { defineConfig } from "@playwright/test";

import base from "./playwright.config";

const storagePort = process.env.E2E_STORAGE_REFUSAL_GATEWAY_PORT ?? "3420";

export default defineConfig({
  ...base,
  webServer:
    base.webServer &&
    [base.webServer].flat().map((server) =>
      server.command.includes("product-gateway.mjs")
        ? {
            ...server,
            reuseExistingServer: false,
            env: {
              ...server.env,
              E2E_STORAGE_REFUSAL_GATEWAY_PORT: storagePort,
            },
          }
        : server,
    ),
  projects: base.projects?.map((project) => ({
    ...project,
    use: {
      ...project.use,
      viewport:
        project.name === "webkit-phone"
          ? { width: 375, height: 667 }
          : project.name === "chromium-phone"
            ? { width: 360, height: 640 }
            : { width: 1280, height: 800 },
    },
  })),
  testDir: "./tests/e2e-storage-refusals",
});
