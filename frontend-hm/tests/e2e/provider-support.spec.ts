import { expect, test } from "@playwright/test";

import { exampleService } from "../fixtures/connection-catalogue";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

test("keeps the tenant company name out of workspace pages and dialogs", async ({
  page,
}) => {
  const company = "Example Services Co.";
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Reading a note",
        messages: [
          { id: "question", type: "human", content: "Read this note." },
        ],
      },
    ],
    features: {
      branding: {
        company_name: company,
        has_logo: true,
        colors: { primary: "#123456", secondary: "#fedcba" },
      },
      telegram: { enabled: true, bots: "ready", reason: null },
    },
  });

  for (const path of [
    "chats/new",
    `chats/${MOCK_THREAD_ID}`,
    "files",
    "synths",
    "attention",
    "scheduled-tasks",
  ]) {
    const features = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/features" && response.ok(),
    );
    await page.goto(`/workspace/${path}`);
    expect((await (await features).json()).branding.company_name).toBe(company);
    await expect(page.locator("main").first()).toBeVisible();
    await expect(page.locator("body")).not.toContainText(company);
    expect(await page.title()).not.toContain(company);
    if (path === "chats/new") {
      const offer = page.getByTestId("telegram-welcome-card");
      await expect(
        offer.getByRole("heading", { name: "Take HartMesh with you" }),
      ).toBeVisible();
      await expect(
        offer.getByText(/Chat with HartMesh on Telegram/),
      ).toBeVisible();
    }
  }

  const menu = page.getByRole("button", { name: "Settings and more" });
  await menu.click();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  await expect(
    settings.getByRole("navigation", { name: "Sections of Settings" }),
  ).toBeVisible();
  await expect(settings).not.toContainText(company);
  await page.keyboard.press("Escape");
  await menu.click();
  await page
    .getByRole("button", { name: "About HartMesh", exact: true })
    .click();
  const about = page.getByRole("dialog");
  await expect(
    about.getByRole("heading", { name: "HartMesh", exact: true }),
  ).toBeVisible();
  await expect(about).not.toContainText(company);
});

for (const width of [1280, 390]) {
  test(
    `support is reachable at ${width}px without sending workspace context`,
    { tag: width === 390 ? "@phone" : [] },
    async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      mockLangGraphAPI(page, { threads: [] });
      await page.route("**/api/features", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            agents_api: { enabled: true },
            branding: {
              company_name: "Customer Co.",
              provider: {
                display_name: "Example Hosting",
                support_url: "https://help.example.test/contact",
              },
            },
          }),
        }),
      );
      let requestHeaders: Record<string, string> = {};
      await page.context().route("https://help.example.test/**", (route) => {
        requestHeaders = route.request().headers();
        return route.fulfill({ status: 200, body: "Support" });
      });
      await page.goto("/workspace/chats/new");
      await expect(
        page.getByRole("link", { name: "Contact Example Hosting support" }),
      ).toBeVisible();
      if (width < 768) {
        await page.locator("[data-sidebar='trigger']:visible").first().click();
      }
      const sidebar = page.locator('[data-sidebar="sidebar"]');
      await expect(sidebar).not.toContainText("Customer Co.");
      await page.getByRole("button", { name: "Settings and more" }).click();
      await expect(page.getByRole("button", { name: /support/i })).toHaveCount(
        0,
      );
      await page.getByRole("button", { name: "About HartMesh" }).click();
      await expect(
        page
          .getByRole("dialog")
          .getByRole("heading", { name: "HartMesh", exact: true }),
      ).toBeVisible();
      const support = page.getByRole("dialog").getByRole("link", {
        name: "Opens Example Hosting's support page",
      });
      await expect(support).toBeVisible();
      await page.screenshot({
        path: test.info().outputPath(`support-${width}.png`),
      });
      const popupPromise = page.waitForEvent("popup");
      await support.click();
      const popup = await popupPromise;
      await popup.waitForLoadState();
      expect(popup.url()).toBe("https://help.example.test/contact");
      expect(requestHeaders.referer).toBeUndefined();
      expect(requestHeaders.authorization).toBeUndefined();
      expect(requestHeaders.cookie).toBeUndefined();
      await popup.close();
    },
  );
}

const supportURL = "https://help.example.test/contact";
const supportName = "Contact Example Hosting support";

for (const surface of [
  { name: "the synth notice", path: "/workspace/synths" },
  { name: "the files notice", path: "/workspace/files" },
  { name: "the Telegram notice", path: "/workspace?settings=channels" },
  {
    name: "the unavailable Connections notice",
    path: "/workspace/chats/new?settings=connections",
    unavailable: true,
  },
  {
    name: "Add by address with a service list",
    path: "/workspace/chats/new?settings=connections",
    open: "Add by address",
  },
  { name: "Integrations", path: "/workspace/chats/new?settings=integrations" },
  {
    name: "private Skills",
    path: "/workspace/chats/new?settings=skills",
    tab: "Private",
  },
]) {
  test(`the workspace support link can be pressed above and below its text in ${surface.name} @phone`, async ({
    page,
    isMobile,
  }) => {
    await page.setViewportSize(
      isMobile ? { width: 360, height: 640 } : { width: 1280, height: 800 },
    );
    mockLangGraphAPI(page, { threads: [] });
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          agents_api: { enabled: true },
          agent_instances: {
            enabled: true,
            administrator: true,
            execution: "unavailable",
            reason: "storage-unavailable",
          },
          storage_spaces: {
            enabled: true,
            state: "unavailable",
            reason: "storage-pool-missing",
          },
          telegram: {
            enabled: true,
            bots: "unavailable",
            reason: "secret-missing",
          },
          branding: {
            provider: {
              display_name: "Example Hosting",
              support_url: supportURL,
            },
          },
          customer_administration: { local_mcp_management: false },
        },
      }),
    );
    if (surface.path === "/workspace/synths") {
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
    }
    await page.route("**/api/telegram-bots", (route) =>
      route.fulfill({
        json: {
          bots: [],
          limits: { per_person: 10, used: 0 },
          settings: null,
          quick_setup: {
            available: false,
            manager_link_id: null,
            manager_username: null,
          },
          pending_creation: null,
          removed_bots: [],
          policies: [],
          read_by_others: [],
        },
      }),
    );
    await page.route("**/api/connections", (route) =>
      route.fulfill({
        json: {
          administrator: true,
          reason: surface.unavailable ? "no-secret" : null,
          sign_in: !surface.unavailable,
          return_address: null,
          returned: null,
          catalogue: "ready",
          categories: [],
          services: [exampleService("sample-mail")],
        },
      }),
    );
    // Only a program's entry calls for the notice with the support link.
    await page.route("**/api/mcp/config", (route) =>
      route.fulfill({
        json: { mcp_servers: { local: { enabled: true, command: "sample" } } },
      }),
    );
    await page
      .context()
      .route(supportURL, (route) =>
        route.fulfill({ status: 200, body: "Support" }),
      );
    await page.goto(surface.path);
    if (surface.open) {
      await page
        .getByRole("button", { name: surface.open, exact: true })
        .click();
    }
    if (surface.tab) {
      await page.getByRole("tab", { name: surface.tab, exact: true }).click();
    }
    const area = surface.open
      ? page.getByRole("dialog", { name: surface.open, exact: true })
      : surface.path.includes("?settings=")
        ? page.getByRole("dialog")
        : page;
    const link = area.getByRole("link", { name: supportName, exact: true });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute("href", supportURL);
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveCSS("text-decoration-line", "underline");
    await link.scrollIntoViewIfNeeded();
    const { height, x, above, below } = await link.evaluate((element) => {
      const text = document.createRange();
      text.selectNodeContents(element);
      const bounds = text.getBoundingClientRect();
      return {
        height: element.getBoundingClientRect().height,
        x: bounds.x + bounds.width / 2,
        above: bounds.top - 4,
        below: bounds.bottom + 4,
      };
    });
    expect(height).toBeGreaterThanOrEqual(isMobile ? 44 : 36);
    for (const y of [above, below]) {
      expect(
        await link.evaluate(
          (element, point) =>
            element.contains(document.elementFromPoint(point.x, point.y)),
          { x, y },
        ),
      ).toBe(true);
      const [popup] = await Promise.all([
        page.waitForEvent("popup"),
        isMobile ? page.touchscreen.tap(x, y) : page.mouse.click(x, y),
      ]);
      await popup.waitForLoadState("domcontentloaded");
      expect(popup.url()).toBe(supportURL);
      await popup.close();
    }
    if (isMobile) {
      await page.setViewportSize({ width: 320, height: 568 });
      await expect
        .poll(() =>
          link.evaluate((element) => {
            const dialog = element.closest('[data-slot="dialog-content"]');
            return Math.max(
              document.documentElement.scrollWidth - window.innerWidth,
              dialog ? dialog.scrollWidth - dialog.clientWidth : 0,
            );
          }),
        )
        .toBe(0);
    }
  });
}
