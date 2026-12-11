import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const search = "**/api/langgraph/threads/search";
const failure = "Your chats could not be loaded.";
const title = "Warehouse shift notes";

async function openRecentChats(page: Page, width: number) {
  await page.setViewportSize({ width, height: 800 });
  await page.goto("/workspace/chats/new");
  if (width === 360) {
    await page.getByRole("button", { name: "Open the menu" }).click();
  }
  const heading = page.getByText("Recent chats", { exact: true });
  await expect(heading).toBeVisible();
  return heading.locator("..");
}

function mockThreads(page: Page) {
  mockLangGraphAPI(page, {
    threads: [{ thread_id: "shift-notes", title }],
  });
}

test.use({ reducedMotion: "reduce" });

for (const width of [360, 1280]) {
  for (const status of [500, 503, 404, "connection-reset"] as const) {
    test(
      `recent chats reports ${status} within ten seconds at ${width}px`,
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        mockThreads(page);
        await page.route(search, (route) =>
          status === "connection-reset"
            ? route.abort("connectionreset")
            : route.fulfill({ status, json: { detail: "Search failed" } }),
        );
        const recent = await openRecentChats(page, width);
        await expect(recent.getByRole("alert")).toHaveText(failure, {
          timeout: 10_000,
        });
        await expect(
          recent.getByRole("button", { name: "Try again" }),
        ).toBeVisible();
        await expect(recent.getByText(/Loading/)).toHaveCount(0);
      },
    );
  }
}

test(
  "Try again starts an immediate read and shows its result",
  { tag: "@phone" },
  async ({ page }) => {
    mockThreads(page);
    let releaseRead!: () => void;
    const reading = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    let retry = false;
    let reachesServer = false;
    await page.route(search, async (route) => {
      if (retry) {
        reachesServer = true;
        await reading;
        return route.fallback();
      }
      return route.fulfill({ status: 500, json: { detail: "Search failed" } });
    });
    const recent = await openRecentChats(page, 360);
    const retryButton = recent.getByRole("button", { name: "Try again" });
    await expect(retryButton).toBeVisible();
    retry = true;
    await retryButton.click();
    await expect.poll(() => reachesServer, { timeout: 1000 }).toBe(true);
    await expect(recent.getByRole("status")).toHaveText("Loading…");
    releaseRead();
    await expect(recent.getByRole("link", { name: title })).toBeVisible();
    await expect(recent.getByRole("alert")).toHaveCount(0);
  },
);

test(
  "an unsuccessful manual retry loads first and then announces the failure again",
  { tag: "@phone" },
  async ({ page }) => {
    mockThreads(page);
    let releaseRead!: () => void;
    const reading = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    let retry = false;
    await page.route(search, async (route) => {
      if (retry) await reading;
      return route.fulfill({ status: 500, json: { detail: "Search failed" } });
    });
    const recent = await openRecentChats(page, 360);
    const error = recent.getByRole("alert");
    await expect(error).toHaveText(failure);
    retry = true;
    await recent.getByRole("button", { name: "Try again" }).click();
    await expect(recent.getByText("Loading…", { exact: true })).toBeVisible();
    await expect(error).toHaveCount(0);
    releaseRead();
    await expect(error).toHaveText(failure, { timeout: 10_000 });
  },
);

test(
  "automatic retries keep one alert in the DOM and replace it on recovery",
  { tag: "@phone" },
  async ({ page }) => {
    mockThreads(page);
    let attempts = 0;
    let recovered = false;
    await page.route(search, (route) => {
      attempts += 1;
      return recovered
        ? route.fallback()
        : route.fulfill({ status: 500, json: { detail: "Search failed" } });
    });
    const recent = await openRecentChats(page, 360);
    const error = recent.getByRole("alert");
    await expect(error).toHaveText(failure);
    const alert = await error.elementHandle();
    const beforeRetry = attempts;
    await expect
      .poll(() => attempts, { timeout: 5000 })
      .toBeGreaterThan(beforeRetry);
    expect(
      await error.evaluate((node, original) => node === original, alert),
    ).toBe(true);
    recovered = true;
    await expect(recent.getByRole("link", { name: title })).toBeVisible({
      timeout: 8000,
    });
    await expect(error).toHaveCount(0);
  },
);
