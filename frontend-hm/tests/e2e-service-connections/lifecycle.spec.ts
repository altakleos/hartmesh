import { writeFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

const fixtureURL = `http://127.0.0.1:${process.env.CONNECTION_FIXTURE_PORT ?? "3913"}`;

const profiles = [
  { id: "gmail", name: "Gmail", kind: "provided" },
  { id: "google-calendar", name: "Google Calendar", kind: "provided" },
  { id: "hubspot", name: "HubSpot", kind: "provided" },
  { id: "notion", name: "Notion", kind: "registered" },
  { id: "atlassian", name: "Atlassian", kind: "registered" },
  { id: "linear", name: "Linear", kind: "registered" },
  { id: "canva", name: "Canva", kind: "registered" },
  { id: "stripe", name: "Stripe", kind: "key" },
  { id: "highlevel", name: "HighLevel", kind: "key" },
];
const journeys = profiles.flatMap((profile) =>
  (profile.kind === "key" ? ["company"] : ["company", "personal"]).map(
    (scope) => ({ profile, scope }),
  ),
);
for (const { profile, scope } of journeys) {
  test(`${profile.name} connects, checks and disconnects a ${scope} account in Settings`, async ({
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
    const section = page
      .locator("section")
      .filter({
        has: page.getByRole("heading", {
          name:
            scope === "company" ? "Company connections" : "Your connections",
          exact: true,
        }),
      })
      .last();
    const row = section
      .getByRole("listitem")
      .filter({ has: page.getByText(profile.name, { exact: true }) });
    const connect = row.getByRole("button", {
      name:
        scope === "personal"
          ? "Connect"
          : profile.kind === "key"
            ? "Enter key"
            : "Connect for the company",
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
    } else if (scope === "company") {
      await modal
        .getByRole("button", { name: "Continue to " + profile.name })
        .click();
    }
    if (profile.kind !== "key") {
      await expect(
        page
          .getByRole("main")
          .getByRole("status")
          .filter({
            hasText: profile.name + " is connected",
          }),
      ).toBeVisible({ timeout: 30_000 });
    }
    await expect(row.getByText("Connected", { exact: true })).toBeVisible();
    await row.getByRole("button", { name: "Check", exact: true }).click();
    await expect(row.getByText("It works.", { exact: true })).toBeVisible();
    const evidence = process.env.CONNECTION_CANDIDATE_EVIDENCE;
    let operation: { service: string; scope: string; tool: string } | undefined;
    if (evidence) {
      const response = await request.post(
        fixtureURL + "/fixture/call/" + profile.id,
      );
      expect(response.status()).toBe(200);
      operation = (await response.json()) as typeof operation;
      expect(operation).toEqual({
        service: profile.id,
        scope,
        tool:
          profile.id === "gmail" ? "get_message" : "get_stripe_account_info",
      });
    }
    await row.getByRole("button", { name: "Disconnect", exact: true }).click();
    const confirmation = page.getByRole("dialog", { name: /Disconnect/ });
    if (profile.id === "gmail" || profile.id === "google-calendar") {
      await expect(confirmation).toContainText(
        "both Gmail and Google Calendar",
      );
    }
    const accountURL = new URL("/api/connections/" + profile.id, baseURL);
    accountURL.searchParams.set("scope", scope);
    let accountDeletes = 0;
    page.on("request", (req) => {
      if (
        req.method() === "DELETE" &&
        new URL(req.url()).pathname.startsWith("/api/connections/")
      )
        accountDeletes++;
    });
    const [deletion] = await Promise.all([
      page.waitForResponse(
        (reply) =>
          reply.request().method() === "DELETE" &&
          reply.url() === accountURL.href,
      ),
      confirmation
        .getByRole("button", { name: "Disconnect", exact: true })
        .click(),
    ]);
    expect(deletion.status()).toBe(200);
    // These four verification profiles publish a revocation endpoint and acknowledge it.
    const canRevoke = ["notion", "atlassian", "linear", "canva"].includes(
      profile.id,
    );
    expect(await deletion.json()).toEqual({ revoked: canRevoke ? true : null });
    await expect(connect).toBeVisible();
    expect(accountDeletes).toBe(1);
    if (evidence && operation) {
      const removed = await request.post(
        fixtureURL + "/fixture/call/" + profile.id,
      );
      expect(removed.status()).toBe(409);
      await writeFile(
        join(evidence, profile.id + ".json"),
        JSON.stringify(operation),
      );
    }
  });
}
