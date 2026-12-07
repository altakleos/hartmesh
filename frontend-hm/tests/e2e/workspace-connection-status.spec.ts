import { expect, test } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

test.use({ viewport: { width: 360, height: 640 } });

test(
  "keeps a conversation and draft open through a failed send and recovery",
  { tag: "@phone" },
  async ({ page }) => {
    test.setTimeout(75_000);
    const thread = `/workspace/chats/${MOCK_THREAD_ID}`;
    const existingReply = "The existing answer stays on the page.";
    // The fixture answers every unknown API with 503. Keep those incidental
    // failures from starting a session check before the send under test.
    await page.route("**/api/**", (route) => route.fulfill({ status: 404 }));
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Example conversation",
          messages: [
            { type: "ai", id: "existing-answer", content: existingReply },
          ],
        },
      ],
    });
    let checks = 0;
    let reachable = false;
    await page.route("**/api/v1/auth/me", (route) => {
      checks++;
      return reachable ? route.fallback() : route.fulfill({ status: 503 });
    });
    let sends = 0;
    await page.route("**/api/langgraph/**/runs/stream", (route) => {
      sends++;
      return route.abort("connectionreset");
    });

    await page.goto(thread);
    const answer = page.getByText(existingReply);
    const composer = page.getByRole("textbox", {
      name: /how can i assist you/i,
    });
    const send = page.getByRole("button", { name: "Send", exact: true });
    const outage = page.getByRole("status").filter({
      hasText:
        "cannot reach its server. What you do now may not be saved or sent. Trying again…",
    });
    await expect(answer).toBeVisible();
    await expect(composer).toBeEditable();
    expect(checks).toBe(0);

    await composer.fill("Send during the restart");
    await send.click();
    await expect.poll(() => sends).toBe(1);
    await expect(outage).toBeVisible();
    await expect(outage).toHaveAttribute("aria-live", "polite");
    await expect(page).toHaveURL(new RegExp(`${thread}$`));
    await expect(composer).toBeEditable();
    await composer.fill("A draft to keep");
    const sameComposer = await composer.elementHandle();

    const bounds = await page.evaluate(() => ({
      width: window.innerWidth,
      contentWidth: document.documentElement.scrollWidth,
    }));
    expect(bounds.contentWidth).toBeLessThanOrEqual(bounds.width);
    for (const element of [outage, composer, send]) {
      const box = await element.boundingBox();
      expect(box).not.toBeNull();
      if (!box)
        throw new Error("The outage notice and composer must be visible");
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(bounds.width);
      expect(box.y + box.height).toBeLessThanOrEqual(640);
    }

    for (const expected of [3, 4, 5]) {
      await expect
        .poll(() => checks, { timeout: 12_000 })
        .toBeGreaterThanOrEqual(expected);
      await expect(outage).toBeVisible();
      await expect(answer).toBeVisible();
      await expect(composer).toHaveValue("A draft to keep");
      await expect(page).toHaveURL(new RegExp(`${thread}$`));
    }

    const checksBeforeRecovery = checks;
    reachable = true;
    const restored = page
      .getByRole("status")
      .filter({ hasText: "Connected again." });
    await expect(restored).toBeVisible({ timeout: 12_000 });
    await expect(outage).toBeHidden();
    await expect(restored).toBeHidden({ timeout: 6_000 });
    await expect(answer).toBeVisible();
    await expect(composer).toHaveValue("A draft to keep");
    expect(await sameComposer?.evaluate((element) => element.isConnected)).toBe(
      true,
    );
    await expect(page).toHaveURL(new RegExp(`${thread}$`));
    expect(checks).toBeGreaterThan(checksBeforeRecovery);
  },
);
