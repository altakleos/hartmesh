import { expect, test, type Page, type Route } from "@playwright/test";

import {
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

/**
 * One request lost on the way, or refused, while a synth's conversation opens.
 */

const DETAILS = /\/api\/agent-instances\/[0-9a-f]{32}$/;
const box = (page: Page) => page.locator("textarea[name='message']");
const said = (page: Page) =>
  page.getByText("That did not work. Refresh the page, then try again.");

/** Answers the first details reads as told; counts all of them. */
async function open(page: Page, first: ((route: Route) => Promise<void>)[]) {
  await setupAgents(page);
  const reads = { count: 0 };
  await page.route(DETAILS, async (route) => {
    const answer = first[reads.count++];
    if (answer) await answer(route);
    else await route.fallback();
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  return reads;
}

for (const [name, answer] of [
  ["aborted", (route: Route) => route.abort("internetdisconnected")],
  ["answered 503", (route: Route) => route.fulfill({ status: 503, json: {} })],
] as const)
  test(`the message box becomes usable when the first details read is ${name}`, async ({
    page,
  }) => {
    const reads = await open(page, [answer]);
    await expect(box(page)).toBeEnabled();
    await expect(said(page)).toHaveCount(0);
    expect(reads.count).toBe(2);
  });

test("nothing lost asks for the details once", async ({ page }) => {
  const reads = await open(page, []);
  await expect(box(page)).toBeEnabled();
  await page.waitForTimeout(2_000);
  expect(reads.count).toBe(1);
});

for (const [status, text] of [
  [403, "That did not work. Refresh the page, then try again."],
  [404, "This conversation is not available to you any more."],
] as const)
  test(`a ${status} says so at once and is not repeated`, async ({ page }) => {
    const refuse = (route: Route) => route.fulfill({ status, json: {} });
    const reads = await open(page, [refuse]);
    await expect(page.getByText(text)).toBeVisible();
    await expect(box(page)).toBeDisabled();
    await page.waitForTimeout(1_500);
    expect(reads.count).toBe(1);
  });
