import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/appearance",
  timeout: 60000,
  fullyParallel: true,
  workers: 3,
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL,
    reducedMotion: "reduce",
    timezoneId: "UTC",
    locale: "en-US",
    deviceScaleFactor: 1,
  },
  projects: ["chromium", "webkit"].flatMap((engine) =>
    [360, 1280].map((width) => ({
      name: engine + "-" + width,
      use: {
        ...devices[engine === "chromium" ? "Desktop Chrome" : "Desktop Safari"],
        launchOptions:
          engine === "chromium"
            ? {
                args: [
                  "--disable-partial-raster",
                  "--default-tile-width=2048",
                  "--default-tile-height=2048",
                ],
              }
            : {},
        deviceScaleFactor: 1,
        hasTouch: width === 360,
        viewport: { width, height: width === 360 ? 640 : 800 },
      },
    })),
  ),
});
