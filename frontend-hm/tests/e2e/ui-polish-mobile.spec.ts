import { expect, test } from "@playwright/test";

import { openConversationMenu } from "./utils/conversation-menu";
import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

test.describe("UI polish mobile regressions", () => {
  test(
    "workspace exposes mobile sidebar navigation from the chat header",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 812 });
      mockLangGraphAPI(page);

      await page.goto("/workspace/chats/new");
      await expect(
        page.getByRole("heading", { name: "New chat", exact: true }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Open the menu" }).click();

      await expect(page.getByRole("link", { name: /new chat/i })).toBeVisible();
      // One entry leads to synths; custom agents are reached from Settings.
      await expect(page.getByRole("link", { name: "Synths" })).toHaveAttribute(
        "href",
        "/workspace/synths",
      );
      await expect(page.getByRole("link", { name: "Synths" })).toBeVisible();
      await expect(
        page.getByRole("link", { name: /agents|assistants|ai employees/i }),
      ).toHaveCount(0);
      await expect
        .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
        .toBeLessThanOrEqual(375);
    },
  );

  test(
    "mobile artifacts open in a drawer without horizontal overflow",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 812 });
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Thread with artifact",
            artifacts: ["reports/mobile-summary.md"],
          },
        ],
      });

      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await openConversationMenu(page);
      await page
        .getByRole("button", { name: /Files in this conversation/ })
        .click();

      await expect(
        page.getByRole("dialog", { name: "Files in this conversation" }),
      ).toBeVisible();
      await expect(page.getByText("mobile-summary.md")).toBeVisible();
      await expect
        .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
        .toBeLessThanOrEqual(375);
    },
  );

  test("global focus ring tokens are visible in light and dark themes", async ({
    page,
  }) => {
    mockLangGraphAPI(page);
    await page.goto("/workspace/chats/new");

    const readRing = () =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement)
          .getPropertyValue("--ring")
          .trim(),
      );

    await page.evaluate(() =>
      document.documentElement.classList.remove("dark"),
    );
    const lightRing = await readRing();
    expect(lightRing).not.toBe("transparent");
    expect(lightRing).not.toBe("");

    await page.evaluate(() => document.documentElement.classList.add("dark"));
    const darkRing = await readRing();
    expect(darkRing).not.toBe("transparent");
    expect(darkRing).not.toBe("");

    // The two themes must resolve to different ring tokens, otherwise the test
    // would pass trivially if <html> were stuck in one mode.
    expect(darkRing).not.toBe(lightRing);
  });
});
