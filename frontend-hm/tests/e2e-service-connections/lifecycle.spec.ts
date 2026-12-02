import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

const fixtureURL = `http://127.0.0.1:${process.env.CONNECTION_FIXTURE_PORT ?? "3913"}`;

for (const profile of [
  { id: "gmail", name: "Gmail", kind: "provided" },
  { id: "notion", name: "Notion", kind: "registered" },
  { id: "stripe", name: "Stripe", kind: "key" },
  { id: "highlevel", name: "HighLevel", kind: "key" },
]) {
  test(`${profile.name} connects, checks and disconnects in Settings`, async ({
    page,
    baseURL,
    request,
  }) => {
    const providers = (await (
      await request.get(fixtureURL + "/fixture")
    ).json()) as Record<string, number>;
    mockLangGraphAPI(page);
    await page.route("**/api/mcp/config", (route) =>
      route.fulfill({ json: { mcp_servers: {} } }),
    );
    await page.route("https://*.provider.test/**", async (route) => {
      const target = new URL(route.request().url());
      const port = providers[target.hostname];
      expect(port).toBeDefined();
      expect(target.pathname).toBe("/authorize");
      const approved = await request.get(
        `http://127.0.0.1:${port}${target.pathname}${target.search}`,
        { maxRedirects: 0 },
      );
      expect(approved.status()).toBe(302);
      const callback = new URL(approved.headers().location!);
      expect(callback.origin).toBe("https://workspace.example");
      await route.fulfill({
        status: 302,
        headers: { location: baseURL! + callback.pathname + callback.search },
      });
    });
    await page.goto("/workspace/chats/new?settings=connections");
    const company = page
      .locator("section")
      .filter({
        has: page.getByRole("heading", {
          name: "Company connections",
          exact: true,
        }),
      })
      .last();
    const row = company
      .getByRole("listitem")
      .filter({ has: page.getByText(profile.name, { exact: true }) });
    const connect = row.getByRole("button", {
      name: profile.kind === "key" ? "Enter key" : "Connect for the company",
      exact: true,
    });
    await connect.click();
    const modal = page.getByRole("dialog", {
      name: new RegExp("Connect " + profile.name + " for the company"),
    });
    if (profile.kind === "key") {
      await modal
        .locator('input[type="password"]')
        .fill(profile.id + "-test-key");
      if (profile.id === "highlevel") {
        await modal.locator('input[type="text"]').fill("test-location");
      }
      await modal.getByRole("button", { name: "Save and check" }).click();
    } else {
      await modal
        .getByRole("button", { name: "Continue to " + profile.name })
        .click();
    }
    await expect(row.getByText("Connected", { exact: true })).toBeVisible();
    await row.getByRole("button", { name: "Check", exact: true }).click();
    await expect(row.getByText("It works.", { exact: true })).toBeVisible();
    await row.getByRole("button", { name: "Disconnect", exact: true }).click();
    await page
      .getByRole("dialog", { name: /Disconnect/ })
      .getByRole("button", { name: "Disconnect", exact: true })
      .click();
    await expect(connect).toBeVisible();
  });
}
