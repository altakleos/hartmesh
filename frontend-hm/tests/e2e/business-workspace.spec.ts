import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

async function mockWorkspace(
  page: Page,
  { technicalScreens }: { technicalScreens: boolean },
) {
  mockLangGraphAPI(page, { features: { firstPage: true } });
  // Routed after the shared mock so these win.
  await page.route("**/api/features", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        agents_api: { enabled: true },
        browser_control: { enabled: true },
        mcp_tasks: { enabled: true },
        first_page: true,
        ui: { technical_screens: technicalScreens },
      }),
    }),
  );
}

test.describe("workspace home", () => {
  test("opens business chat directly on the composer", async ({ page }) => {
    await mockWorkspace(page, { technicalScreens: false });
    await Promise.all([
      page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === "/api/features" && response.ok(),
      ),
      page.goto("/workspace/chats/new"),
    ]);

    const composer = page.getByPlaceholder("Type your message");
    await expect(composer).toBeVisible({ timeout: 15_000 });
    await expect(
      page.getByText("Pick one to fill the message box", { exact: false }),
    ).toHaveCount(0);
    await expect(
      page.getByText("Welcome to HartMesh.", { exact: false }),
    ).toHaveCount(0);
    await expect(page.getByText("Hello, again!", { exact: true })).toHaveCount(
      0,
    );
    await expect(page.getByText("👋", { exact: true })).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Surprise", exact: true }),
    ).toHaveCount(0);
    await expect(page.getByText(/is AI and can make mistakes/)).toHaveCount(0);
    await composer.fill("Help me plan the month.");
    await expect(composer).toHaveValue("Help me plan the month.");
  });

  test("offers the first-chat actions without suggested prompts while the technical screens are on", async ({
    page,
  }) => {
    await mockWorkspace(page, { technicalScreens: true });
    await page.goto("/workspace/chats/new");

    await expect(
      page.getByRole("heading", { name: "New chat", exact: true }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(
      page.getByRole("button", { name: /^Type a question/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Surprise", exact: true }),
    ).toHaveCount(0);
    await expect(page.getByText(/is AI and can make mistakes/)).toHaveCount(0);
    // The switch is about technical screens; Home gets no pitch from it.
    await expect(
      page.getByText("Welcome to HartMesh.", { exact: false }),
    ).toHaveCount(0);
  });
});
