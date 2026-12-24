import { expect, test } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { prepareTaskAttention } from "./utils/attention-tasks";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const chats = Array.from({ length: 200 }, (_, index) => ({
  thread_id:
    index === 0
      ? MOCK_THREAD_ID
      : `00000000-0000-0000-0001-${String(index).padStart(12, "0")}`,
  title: `Reading notes ${index + 1}`,
  updated_at: new Date(
    Date.UTC(2025, 8, 1, 3, 0, 0) - index * 60_000,
  ).toISOString(),
}));

for (const tasks of [false, true])
  test(
    `the button of the menu has its icon in the middle, with tasks of synths ${tasks}`,
    { tag: "@phone" },
    async ({ page }) => {
      if (tasks) await prepareTaskAttention(page);
      else mockLangGraphAPI(page);
      await page.setViewportSize({ width: 390, height: 780 });
      await page.goto("/workspace/attention");
      const button = page.getByRole("button", {
        name: tasks ? "Open the menu, 3 waiting for you" : "Open the menu",
        exact: true,
      });
      await expect(button).toBeVisible();
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        const off = await button.evaluate((element) => {
          const outer = element.getBoundingClientRect();
          const icon = element.querySelector("svg")!.getBoundingClientRect();
          return [
            icon.left + icon.width / 2 - outer.left - outer.width / 2,
            icon.top + icon.height / 2 - outer.top - outer.height / 2,
          ].map(Math.abs);
        });
        expect(Math.max(...off)).toBeLessThan(0.6);
      }
    },
  );

test(
  "menu uses one overlay or a 288px column at each breakpoint",
  { tag: "@phone" },
  async ({ page }) => {
    test.setTimeout(60_000);
    mockLangGraphAPI(page, { threads: chats });
    await page.goto("/workspace/chats/new");

    for (const width of [320, 360, 768, 1023, 1024, 1280, 1920]) {
      await page.setViewportSize({ width, height: 640 });
      if (width < 1024) {
        await page.getByRole("button", { name: "Open the menu" }).click();
        const sheet = page.getByRole("dialog", { name: "Menu", exact: true });
        await expect(sheet).toBeVisible();
        for (const label of [
          "Attention",
          "Chats",
          "Synths",
          "Files",
          "Scheduled tasks",
        ]) {
          await expect(
            sheet.getByRole("link", { name: label, exact: true }),
          ).toBeInViewport();
        }
        await expect(
          sheet.getByRole("button", { name: /Settings and more/ }),
        ).toBeInViewport();
        await expect(
          sheet.getByRole("button", { name: "More", exact: true }),
        ).toHaveCount(0);
        await sheet.getByRole("button", { name: "Close the menu" }).click();
        await expect(sheet).toBeHidden();
        expect(
          await page
            .locator("#workspace-content")
            .evaluate((el) => el.getBoundingClientRect().width),
        ).toBe(width);
      } else {
        await expect(page.locator('[data-slot="sidebar-gap"]')).toHaveCSS(
          "width",
          "288px",
        );
        await expect(
          page.getByRole("button", { name: "Hide the menu" }),
        ).toBeVisible();
      }
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBeLessThanOrEqual(width);
    }
  },
);

test(
  "a phone selection closes the menu for a place, conversation, or new chat",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    mockLangGraphAPI(page, { threads: chats.slice(0, 3) });
    await page.goto("/workspace/chats/new");
    for (const [label, path] of [
      ["Files", /\/workspace\/files/],
      ["Reading notes 1", new RegExp(MOCK_THREAD_ID)],
      ["New chat", /\/workspace\/chats\/new/],
    ] as const) {
      await page.getByRole("button", { name: "Open the menu" }).click();
      const sheet = page.getByRole("dialog", { name: "Menu", exact: true });
      await sheet.getByRole("link", { name: label, exact: true }).click();
      await expect(page).toHaveURL(path);
      await expect(sheet).toBeHidden();
    }
  },
);

test(
  "keyboard first reaches the skip link and the menu keeps visible focus",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    mockLangGraphAPI(page);
    await page.goto("/workspace/chats/new");
    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("link", { name: "Skip to the message box" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("[data-message-box]").first()).toBeFocused();
    const trigger = page.getByRole("button", { name: "Hide the menu" });
    await trigger.focus();
    await trigger.press("Enter");
    const open = page.getByRole("button", { name: "Open the menu" });
    await expect(open).toBeFocused();
    await open.press("Enter");
    const files = page
      .locator("#workspace-menu")
      .getByRole("link", { name: "Files", exact: true });
    await files.focus();
    await expect(files).toHaveCSS("outline-width", "2px");
  },
);

test(
  "the Files page starts at the content skip link",
  { tag: "@phone" },
  async ({ page }) => {
    mockLangGraphAPI(page);
    await page.goto("/workspace/files");
    await expect(page.getByRole("heading", { name: "My files" })).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("link", { name: "Skip to the content" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#workspace-content")).toBeFocused();
  },
);

for (const { path, field, destination, label } of [
  {
    path: "/workspace/chats",
    field: 'input[type="search"]',
    destination: "#workspace-content",
    label: "Skip to the content",
  },
  {
    path: "/workspace/agents/new",
    field: 'input[placeholder="e.g. code-reviewer"]',
    destination: "#workspace-content",
    label: "Skip to the content",
  },
  {
    path: "/workspace/agents/test-agent/chats/new",
    field: "[data-message-box]",
    destination: "[data-message-box]",
    label: "Skip to the message box",
  },
]) {
  test(
    `the skip link precedes the first field on ${path}`,
    { tag: "@phone" },
    async ({ page }) => {
      mockLangGraphAPI(page, { agents: [{ name: "test-agent" }] });
      await page.goto(path);
      await expect(page.locator(field).first()).toBeVisible();
      await page.keyboard.press("Tab");
      await expect(page.getByRole("link", { name: label })).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(page.locator(destination).first()).toBeFocused();
    },
  );
}

test(
  "recent chats distinguish empty and failed lists and can retry",
  { tag: "@phone" },
  async ({ page }) => {
    test.setTimeout(75_000);
    await page.setViewportSize({ width: 360, height: 640 });
    mockLangGraphAPI(page, { threads: [] });
    let state: "loading" | "empty" | "failed" | "filled" = "loading";
    let requests = 0;
    let endLoading!: () => void;
    const loading = new Promise<void>((resolve) => {
      endLoading = resolve;
    });
    await page.route("**/api/langgraph/threads/search", async (route) => {
      requests++;
      if (state === "loading") await loading;
      if (state === "failed") return route.fulfill({ status: 400, json: {} });
      await route.fulfill({
        json:
          state === "filled"
            ? [
                {
                  thread_id: MOCK_THREAD_ID,
                  values: { title: "Notes after retry" },
                  metadata: {},
                  updated_at: "2026-07-01T12:00:00Z",
                },
              ]
            : [],
      });
    });
    await page.goto("/workspace/chats/new");
    const menu = page.getByRole("dialog", { name: "Menu", exact: true });
    const toggle = page.getByRole("button", { name: "Open the menu" });
    try {
      await toggle.click();
      await expect(menu.getByText("Loading…", { exact: true })).toBeVisible();
      state = "empty";
      endLoading();
      await expect(
        menu.getByText("No chats yet. Your conversations will be listed here."),
      ).toBeVisible();
      await expect(menu.getByText("Channels", { exact: true })).toHaveCount(0);
      state = "failed";
      await page.reload();
      await toggle.click();
      await expect(
        menu
          .getByRole("alert")
          .filter({ hasText: "Your chats could not be loaded." }),
      ).toBeVisible({ timeout: 25_000 });
      const before = requests;
      state = "filled";
      await menu.getByRole("button", { name: "Try again" }).click();
      await expect(
        menu.getByRole("link", { name: "Notes after retry" }),
      ).toBeVisible();
      expect(requests).toBeGreaterThan(before);
    } finally {
      endLoading();
    }
  },
);

test(
  "account menu wraps an address and submits sign out",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    mockLangGraphAPI(page);
    const email = "u".repeat(60) + "@example.com";
    const name = "Jordan Park";
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "default",
          name,
          email,
          system_role: "user",
          needs_setup: false,
        },
      }),
    );
    await page.goto("/workspace/chats/new");
    await expect(page.getByTestId("add-attachments-button")).toBeVisible();
    await refreshAccount(page);
    await page.getByRole("button", { name: "Open the menu" }).click();
    await page
      .getByRole("button", { name: `Signed in as ${name}. Settings and more` })
      .click();
    const account = page.getByRole("dialog", { name });
    const address = account.getByText(`Signed in as ${email}`);
    await expect(address).toBeVisible();
    expect(
      await address.evaluate(
        (element) =>
          element.scrollWidth <= element.clientWidth &&
          element.getBoundingClientRect().height >
            parseFloat(getComputedStyle(element).lineHeight),
      ),
    ).toBe(true);
    const logout = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        new URL(request.url()).pathname === "/api/v1/auth/logout",
    );
    await account.getByRole("button", { name: "Sign out" }).click();
    await logout;
    await expect(account).toBeHidden();
  },
);
