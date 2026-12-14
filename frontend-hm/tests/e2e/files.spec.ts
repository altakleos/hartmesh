import { expect, test } from "@playwright/test";

import { installLegacyReportPlugin } from "./utils/legacy-report-plugin";
import { mockLangGraphAPI } from "./utils/mock-api";

const AUGUST = {
  path: "Reports/2026-08-business-review.pdf",
  name: "2026-08-business-review.pdf",
  size: 48_213,
  modified: Date.now() / 1000 - 3600,
  virtual_path: "/mnt/user-data/files/Reports/2026-08-business-review.pdf",
  url: "/api/files/Reports/2026-08-business-review.pdf",
};

test.describe("My files", () => {
  test("is reachable from the sidebar and lists what was kept", async ({
    page,
  }) => {
    mockLangGraphAPI(page, { threads: [], files: [AUGUST] });
    await installLegacyReportPlugin(page);

    await page.goto("/workspace/chats/new");
    await page
      .locator("[data-sidebar='sidebar']")
      .locator("a[href='/workspace/files']")
      .click();
    await page.waitForURL("**/workspace/files");
    await expect(page).toHaveTitle("Files - HartMesh");
    const bar = page.locator("header").filter({
      has: page.locator("[data-sidebar=trigger]"),
    });
    await expect(bar.getByText("Files", { exact: true })).toBeVisible();
    await expect(bar.getByRole("link")).toHaveCount(0);
    await expect(
      page.getByRole("tab", { name: "My files", exact: true, selected: true }),
    ).toBeVisible();

    await page
      .getByRole("link", { name: "Reports Folder", exact: true })
      .click();
    await page.getByRole("link", { name: new RegExp(AUGUST.name) }).click();
    const row = page.getByRole("region", { name: AUGUST.name, exact: true });
    await expect(row).toBeVisible({ timeout: 15_000 });
    await expect(page).toHaveURL(/folder=Reports&file=Reports%2F/);
    await expect(row).toContainText("48 KB");
    await expect(row.getByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      /\/api\/files\/Reports\/.*\?download=true$/,
    );
  });

  test("older Gateways keep the file available and offer no path-only deletion", async ({
    page,
  }) => {
    mockLangGraphAPI(page, { threads: [], files: [AUGUST] });
    await installLegacyReportPlugin(page);
    await page.goto("/workspace/files");
    await page
      .getByRole("link", { name: "Reports Folder", exact: true })
      .click();
    await page.getByRole("link", { name: new RegExp(AUGUST.name) }).click();
    const row = page.getByRole("region", { name: AUGUST.name, exact: true });
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: "More", exact: true }).click();
    await expect(
      page.getByRole("dialog").getByRole("button", { name: /Delete|Remove/ }),
    ).toHaveCount(0);
  });
});

test("same-page Shared navigation and browser history follow the URL", async ({
  page,
}) => {
  mockLangGraphAPI(page, { threads: [], files: [AUGUST] });
  await installLegacyReportPlugin(page);
  await page.route("**/api/shared", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ files: [], count: 0, truncated: false }),
    }),
  );
  await page.goto("/workspace/files");
  await page.getByRole("link", { name: "Reports Folder", exact: true }).click();
  await page.getByRole("link", { name: new RegExp(AUGUST.name) }).click();
  await page.route("**/api/shared/publish", (route) =>
    route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        ...AUGUST,
        virtual_path:
          "/mnt/user-data/shared/Reports/2026-08-business-review.pdf",
        can_remove: true,
      }),
    }),
  );
  await page.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("button", { name: /^Share with everyone/ }).click();
  await expect(
    page.getByText("Shared with everyone at the company."),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Company shared", exact: true }).click();
  await expect(
    page.getByRole("tab", {
      name: "Company shared",
      exact: true,
      selected: true,
    }),
  ).toBeVisible();
  await expect(page).toHaveTitle("Files - HartMesh");
  await page.goBack();
  await expect(
    page.getByRole("tab", { name: "My files", exact: true, selected: true }),
  ).toBeVisible();
  await page.goForward();
  await expect(
    page.getByRole("tab", {
      name: "Company shared",
      exact: true,
      selected: true,
    }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "My files", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/files$/);
  await expect(
    page.getByRole("tab", { name: "My files", exact: true, selected: true }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Company shared", exact: true }).click();
  await expect(page).toHaveURL(/\?tab=shared$/);
  await page.reload();
  await expect(
    page.getByRole("tab", {
      name: "Company shared",
      exact: true,
      selected: true,
    }),
  ).toBeVisible();
  await page.evaluate(() => window.history.pushState(null, "", "?tab=unknown"));
  await expect(
    page.getByRole("tab", { name: "My files", exact: true, selected: true }),
  ).toBeVisible();
});
