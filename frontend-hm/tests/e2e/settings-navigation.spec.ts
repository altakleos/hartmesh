import { expect, test, type Page } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { mockLangGraphAPI } from "./utils/mock-api";

const pageAddress = "/workspace/chats/new";
const menuName = "Settings and more";
const sectionsLabel = "Sections of Settings";

async function openAsMockedReader(page: Page) {
  const hydrated = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/api/features",
  );
  await page.goto(pageAddress);
  await hydrated;
  await refreshAccount(page);
}

async function openMenu(page: Page) {
  if ((page.viewportSize()?.width ?? 1280) < 1024) {
    await page.locator("[data-sidebar='trigger']:visible").first().click();
  }
  await page.getByRole("button", { name: menuName }).click();
}

async function openSettings(page: Page) {
  await openMenu(page);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      agentsApiEnabled: true,
      telegram: { enabled: false, bots: "unavailable", reason: null },
    },
  });
  const section = { summary: "", updatedAt: "" };
  await page.route("**/api/memory", (route) =>
    route.fulfill({
      json: {
        version: "1",
        lastUpdated: "",
        user: {
          workContext: section,
          personalContext: section,
          topOfMind: section,
        },
        history: {
          recentMonths: section,
          earlierContext: section,
          longTermBackground: section,
        },
        facts: [],
      },
    }),
  );
  await page.route("**/api/connections", (route) =>
    route.fulfill({
      json: {
        services: [],
        administrator: true,
        sign_in: true,
        reason: null,
        returned: null,
        return_address: null,
      },
    }),
  );
});

test("phone Settings opens a section, returns focus and closes every step @phone", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "Phone interaction");
  await page.goto(pageAddress + "?source=test");
  await openSettings(page);
  await expect(page).toHaveURL(/settings=list/);
  await expect(
    page.getByRole("heading", { name: "Settings", exact: true }),
  ).toBeFocused();
  const navigation = page.getByRole("navigation", { name: sectionsLabel });
  const notifications = navigation.getByRole("button", {
    name: /^Notifications/,
  });
  const rows = await navigation.getByRole("button").allTextContents();
  expect(rows.slice(0, 8).map((name) => name.trim())).toEqual([
    expect.stringMatching(/^Account/),
    expect.stringMatching(/^Appearance/),
    expect.stringMatching(/^Notifications/),
    expect.stringMatching(/^(Channels|Telegram)/),
    expect.stringMatching(/^Memory/),
    expect.stringMatching(/^Connections/),
    expect.stringMatching(/^Who can see what/),
    expect.stringMatching(/^About/),
  ]);
  for (const goBack of [
    () => page.getByRole("button", { name: "Back to Settings" }).click(),
    () => page.goBack(),
    () => page.keyboard.press("Escape"),
  ]) {
    await notifications.click();
    await expect(page).toHaveURL(/settings=notification/);
    await expect(
      page.getByRole("heading", { name: "Notifications", exact: true }).first(),
    ).toBeFocused();
    await goBack();
    await expect(notifications).toBeFocused();
  }
  await notifications.click();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/chats\/new\?source=test$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.locator("[data-sidebar='trigger']:visible").first(),
  ).toBeFocused();
});

test("Settings reload and deep links preserve the requested section @phone", async ({
  page,
  isMobile,
}) => {
  await page.goto(pageAddress + "?settings=appearance&source=test");
  await expect(
    page.getByRole("heading", { name: "Appearance", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Appearance", exact: true }),
  ).toBeVisible();
  if (isMobile) {
    await page.getByRole("button", { name: "Back to Settings" }).click();
    await expect(
      page.getByRole("navigation", { name: sectionsLabel }),
    ).toBeVisible();
  }
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page).toHaveURL(/\?source=test$/);
  await openMenu(page);
  await page.getByRole("button", { name: "About HartMesh" }).click();
  await expect(
    page.getByRole("heading", { name: "About", exact: true }),
  ).toBeVisible();
  if (isMobile) {
    await page.getByRole("button", { name: "Back to Settings" }).click();
    await expect(
      page.getByRole("navigation", { name: sectionsLabel }),
    ).toBeVisible();
  }
});

test("desktop Settings uses one history step and marks the open row", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "Desktop interaction");
  await page.goto(pageAddress);
  const length = await page.evaluate(() => history.length);
  await openSettings(page);
  const nav = page.getByRole("navigation", { name: sectionsLabel });
  const account = nav.getByRole("button", { name: /^Account/ });
  await expect(account).toHaveAttribute("aria-current", "page");
  await expect(account).toBeFocused();
  const appearance = nav.getByRole("button", { name: /^Appearance/ });
  await appearance.click();
  await expect(appearance).toHaveAttribute("aria-current", "page");
  expect(await page.evaluate(() => history.length)).toBe(length + 1);
  await page.goBack();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("Back closes the dialog above the section before closing Settings @phone", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "Phone interaction");
  await page.goto(pageAddress);
  await openSettings(page);
  await page
    .getByRole("navigation", { name: sectionsLabel })
    .getByRole("button", { name: /^Memory/ })
    .click();
  await page.getByRole("button", { name: "Add a fact" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a fact" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(dialog.locator(":focus")).toHaveCount(1);
  await page.goBack();
  await expect(dialog).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Memory", exact: true }).first(),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("navigation", { name: sectionsLabel }),
  ).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

for (const width of [320, 360, 375, 768, 1280]) {
  test(`Settings keeps rows and controls inside the visible window at ${width}px @phone`, async ({
    page,
    isMobile,
  }) => {
    if (width >= 768) test.skip(isMobile, "Desktop viewport");
    if (width < 768) test.skip(!isMobile, "Phone viewport");
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "reader",
          name: "A".repeat(60),
          email: `${"b".repeat(60)}@example.org`,
          system_role: "admin",
          needs_setup: false,
        },
      }),
    );
    await page.setViewportSize({ width, height: 640 });
    for (const theme of ["light", "dark"]) {
      await page.addInitScript(
        (theme) => localStorage.setItem("theme", theme),
        theme,
      );
      await openAsMockedReader(page);
      await openSettings(page);
      const panel = page.getByRole("dialog", { name: "Settings" });
      const list = panel.getByRole("navigation", { name: sectionsLabel });
      await expect(list.getByRole("button", { name: "Account" })).toBeVisible();
      const minimum = isMobile ? 44 : 36;
      const sizes = await panel.evaluate((panel) => {
        const { height } = panel.getBoundingClientRect();
        return {
          height,
          pageWidth: document.documentElement.scrollWidth,
          contentWidth: panel.clientWidth,
          scrollWidth: panel.scrollWidth,
          targets: Array.from(panel.querySelectorAll("button")).map(
            (button) => ({
              name: button.getAttribute("aria-label") ?? button.textContent,
              height: button.offsetHeight,
            }),
          ),
        };
      });
      expect(sizes.height).toBeLessThanOrEqual(616);
      expect(sizes.pageWidth).toBeLessThanOrEqual(width);
      expect(sizes.scrollWidth).toBeLessThanOrEqual(sizes.contentWidth);
      expect(sizes.targets.filter(({ height }) => height < minimum)).toEqual(
        [],
      );
      await expect(
        list.getByRole("button", { name: "People and seats" }),
      ).toBeVisible();
      if (isMobile) await list.getByRole("button", { name: "Account" }).click();
      const section = page
        .getByRole("dialog")
        .getByRole("region", { name: "Account" });
      await expect(
        section.getByText(`${"b".repeat(60)}@example.org`, { exact: true }),
      ).toBeVisible();
      expect(
        await section.evaluate(
          (element) => element.scrollWidth <= element.clientWidth,
        ),
      ).toBe(true);
    }
  });
}

test("a member sees current values and no administrator rows @phone", async ({
  page,
  isMobile,
}) => {
  test.skip(!isMobile, "Phone interaction");
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "reader",
        name: "Avery Reed",
        email: "avery@example.org",
        system_role: "user",
        needs_setup: false,
      },
    }),
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        ui: { technical_screens: false },
        telegram: { enabled: false, bots: "unavailable", reason: "off" },
      },
    }),
  );
  await page.route("**/api/connections", (route) =>
    route.fulfill({
      json: {
        administrator: false,
        sign_in: true,
        reason: null,
        services: [
          {
            service_id: "sample-mail",
            name: "Sample Mail",
            status: "on",
            personal: { state: "needs-reconnect" },
            company: null,
          },
        ],
      },
    }),
  );
  await page.addInitScript(() => {
    Object.defineProperty(window, "Notification", {
      value: { permission: "denied" },
    });
  });
  await openAsMockedReader(page);
  await openSettings(page);
  const list = page.getByRole("navigation", { name: sectionsLabel });
  await expect(list.getByRole("button", { name: "Account" })).toContainText(
    "Avery Reed",
  );
  await expect(
    list.getByRole("button", { name: "Notifications" }),
  ).toContainText("Blocked in this browser");
  await expect(list.getByRole("button", { name: "Connections" })).toContainText(
    "1 needs reconnecting",
  );
  await expect(list.getByRole("button", { name: "Telegram" })).toContainText(
    "Not set up for your company",
  );
  await expect(
    list.getByRole("heading", { name: "For administrators" }),
  ).toHaveCount(0);
});

test("keyboard navigation stays in Settings and opens rows with Space and Enter", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "Keyboard navigation on desktop");
  await page.goto(pageAddress);
  await openSettings(page);
  const panel = page.getByRole("dialog", { name: "Settings" });
  const account = panel.getByRole("button", { name: "Account", exact: true });
  await expect(account).toBeFocused();
  const appearance = panel.getByRole("button", {
    name: "Appearance",
    exact: true,
  });
  await page.keyboard.press("Tab");
  await expect(appearance).toBeFocused();
  await page.keyboard.press("Space");
  await expect(appearance).toHaveAttribute("aria-current", "page");
  const notifications = panel.getByRole("button", {
    name: "Notifications",
    exact: true,
  });
  await page.keyboard.press("Tab");
  await expect(notifications).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(notifications).toHaveAttribute("aria-current", "page");
  for (let step = 0; step < 14; step++) {
    await page.keyboard.press("Tab");
    await expect(panel.locator(":focus")).toHaveCount(1);
  }
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
});
