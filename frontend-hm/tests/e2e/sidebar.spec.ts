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

  test("Synths button is disabled with a hover tooltip when agent_instances is off", async ({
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
    // Chats remains a real link; Synths is no longer a navigable link.
    await expect(sidebar.locator("a[href='/workspace/chats']")).toBeVisible({
      timeout: 15_000,
    });
    await expect(sidebar.locator("a[href='/workspace/synths']")).toHaveCount(0);

    // The disabled Synths button is rendered and announces its disabled state.
    const button = sidebar.getByRole("button", { name: "Synths" });
    await expect(button).toHaveAttribute("aria-disabled", "true");
    // Its reason arrives with the features, which replace the first rendering.
    await expect(button).toHaveAttribute("aria-describedby", /.+/);

    // The button itself has pointer-events suppressed; force the hover so the
    // event reaches the wrapping tooltip-trigger span that surfaces the tooltip.
    await button.hover({ force: true });
    const reason = "Synths are not available right now.";
    await expect(page.getByText(reason).first()).toBeVisible({
      timeout: 5_000,
    });

    // Keyboard/screen-reader users get the reason too: the disabled entry
    // stays in the tab order (focusable) and is wired to a visually-hidden
    // description rather than relying on the hover-only tooltip.
    const describedById = await button.getAttribute("aria-describedby");
    expect(describedById).toBeTruthy();
    await expect(page.locator(`#${describedById}`)).toHaveText(reason);
    await button.focus();
    await expect(button).toBeFocused();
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
