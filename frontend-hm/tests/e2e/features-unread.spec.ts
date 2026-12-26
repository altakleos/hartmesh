import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

/** What the server offers can't be read; how often it was asked. */
async function unread(page: Page) {
  mockLangGraphAPI(page);
  const server = { asked: 0, held: false };
  await page.route("**/api/features", async (route) => {
    server.asked += 1;
    if (!server.held) await route.fulfill({ status: 503, json: {} });
  });
  return server;
}
const noFiles = (page: Page) =>
  page.getByText("Files are not available right now.", { exact: false });

for (const address of ["/workspace/files", "/workspace/chats/new"])
  test(`${address} asks a few times what the server offers, and not without end`, async ({
    page,
  }) => {
    const server = await unread(page);
    await page.goto(address);
    await expect(noFiles(page).first()).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(1_000);
    const { asked } = server;
    // A round with its two repeats takes three seconds.
    await page.waitForTimeout(8_000);
    expect(server.asked).toBe(asked);
  });

test("a new chat goes on saying that files are not available while it asks again", async ({
  page,
}) => {
  const server = await unread(page);
  await page.goto("/workspace/chats/new");
  await expect(noFiles(page)).toBeVisible({ timeout: 15_000 });
  const { asked } = server;
  server.held = true;
  await page.evaluate(() =>
    window.dispatchEvent(new Event("visibilitychange")),
  );
  await expect.poll(() => server.asked).toBe(asked + 1);
  await page.waitForTimeout(500);
  await expect(noFiles(page)).toBeVisible();
});
