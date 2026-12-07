import { expect, test } from "@playwright/test";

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
  await page.getByRole("menuitem", { name: "Settings", exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  await expect(
    settings.getByText("Adjust how HartMesh looks and behaves for you."),
  ).toBeVisible();
  await expect(settings).not.toContainText(company);
  await page.keyboard.press("Escape");
  await menu.click();
  await page
    .getByRole("menuitem", { name: "About HartMesh", exact: true })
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
      await expect(
        page.getByRole("menuitem", { name: /support/i }),
      ).toHaveCount(0);
      await page.getByRole("menuitem", { name: "About HartMesh" }).click();
      await expect(
        page
          .getByRole("dialog")
          .getByRole("heading", { name: "HartMesh", exact: true }),
      ).toBeVisible();
      const support = page.getByRole("dialog").getByRole("link", {
        name: "Contact Example Hosting support",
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
