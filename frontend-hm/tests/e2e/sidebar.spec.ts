import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

test.describe("Sidebar navigation", () => {
  test("sidebar contains Chats and Synths nav links", async ({ page }) => {
    mockLangGraphAPI(page);

    await page.goto("/workspace/chats/new");

    // Sidebar uses data-sidebar="menu-button" with asChild rendering on <Link>
    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.locator("a[href='/workspace/chats']")).toBeVisible({
      timeout: 15_000,
    });
    await expect(sidebar.locator("a[href='/workspace/synths']")).toBeVisible();
    for (const old of ["assistants", "employees", "agents"])
      await expect(sidebar.locator(`a[href='/workspace/${old}']`)).toHaveCount(
        0,
      );
  });

  test("Synths link navigates to the synths page", async ({ page }) => {
    mockLangGraphAPI(page, { features: { agentInstancesEnabled: true } });
    await page.route("**/api/agent-instances?*", (route) =>
      route.fulfill({
        json: {
          instances: [],
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
          unfinished: [],
          loaded_at: "2026-01-01T12:00:00Z",
        },
      }),
    );

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    const link = sidebar.locator("a[href='/workspace/synths']");
    await expect(link).toBeVisible({ timeout: 15_000 });
    await link.click();

    await page.waitForURL("**/workspace/synths");
    await expect(
      page.getByRole("heading", { name: "Synths", exact: true }),
    ).toBeVisible();
  });

  test("Synths opens the availability explanation from an ordinary sidebar link", async ({
    page,
  }) => {
    mockLangGraphAPI(page);
    await page.route("**/api/features", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          agents_api: { enabled: true },
          agent_instances: {
            enabled: false,
            execution: "unavailable",
            reason: null,
          },
        }),
      }),
    );

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.locator("a[href='/workspace/chats']")).toBeVisible({
      timeout: 15_000,
    });
    const link = sidebar.getByRole("link", { name: "Synths", exact: true });
    await expect(link).toBeVisible();
    await expect(link).not.toHaveAttribute("aria-disabled");
    await expect(link).not.toHaveAttribute("aria-describedby");
    await link.hover();
    const reason = "Synths are not available right now.";
    await expect(page.getByText(reason)).toHaveCount(0);
    await link.evaluate((element: HTMLElement) =>
      element.focus({ preventScroll: true }),
    );
    await expect(link).toBeFocused();
    await page.keyboard.press("Enter");
    await page.waitForURL("**/workspace/synths");
    await expect(page.getByText(reason, { exact: true })).toBeVisible();
  });

  test(
    "mobile welcome layout stays within viewport and opens sidebar",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 664 });
      mockLangGraphAPI(page);

      await page.context().addCookies([
        {
          name: "locale",
          value: "zh-CN",
          url: test.info().project.use.baseURL!,
        },
      ]);
      await page.goto("/workspace/chats/new");
      await expect(page.getByTestId("add-attachments-button")).toBeVisible();

      const viewportWidth = page.viewportSize()?.width ?? 390;
      const expectInsideViewport = async (
        locator: ReturnType<typeof page.locator>,
      ) => {
        await expect(locator).toBeVisible({ timeout: 15_000 });
        const box = await locator.boundingBox();
        expect(box).not.toBeNull();
        expect(box!.x).toBeGreaterThanOrEqual(-1);
        expect(box!.x + box!.width).toBeLessThanOrEqual(viewportWidth + 1);
      };

      await expectInsideViewport(
        page.getByRole("heading", { name: "新对话", exact: true }),
      );
      await expectInsideViewport(page.getByRole("textbox").first());
      await expect(page.locator("[data-slot='suggestions-list']")).toHaveCount(
        0,
      );

      const mobileSidebarTrigger = page
        .locator("[data-sidebar='trigger']:visible")
        .first();
      await expect(mobileSidebarTrigger).toBeVisible();
      const triggerBox = await mobileSidebarTrigger.boundingBox();
      expect(triggerBox).not.toBeNull();
      const triggerReceivesPointerEvents = await page.evaluate(
        ({ x, y }) => {
          const trigger = document.elementFromPoint(x, y);
          return trigger?.closest("[data-sidebar='trigger']") !== null;
        },
        {
          x: triggerBox!.x + triggerBox!.width / 2,
          y: triggerBox!.y + triggerBox!.height / 2,
        },
      );
      expect(triggerReceivesPointerEvents).toBe(true);
      await page.mouse.click(
        triggerBox!.x + triggerBox!.width / 2,
        triggerBox!.y + triggerBox!.height / 2,
      );

      const mobileSidebar = page.locator(
        "[data-mobile='true'][data-sidebar='sidebar']",
      );
      await expect(mobileSidebar).toBeVisible();
      await expect(
        mobileSidebar.locator("a[href='/workspace/chats']"),
      ).toBeVisible();
      await expect(
        mobileSidebar.locator("a[href='/workspace/synths']"),
      ).toBeVisible();
    },
  );
});
