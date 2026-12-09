import { writeFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

import { fixtureURL, routeApproval } from "./provider";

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
    mockLangGraphAPI(page);
    await page.route("**/api/mcp/config", (route) =>
      route.fulfill({ json: { mcp_servers: {} } }),
    );
    await routeApproval(page, request, baseURL!);
    await page.goto("/workspace/chats/new?settings=connections");
    const company = page.getByRole("dialog", {
      name: "Company connections",
      exact: true,
    });
    const openService = (name: string) =>
      page.getByRole("button", { name, exact: true }).click();
    const personalSheet = page.getByRole("dialog", {
      name: profile.name,
      exact: true,
    });
    const companyRow = company
      .getByRole("listitem")
      .filter({ has: page.getByText(profile.name, { exact: true }) });
    if (scope === "company") await openService("Company connections");
    else await openService(profile.name);
    const actions = scope === "company" ? companyRow : personalSheet;
    const connect = actions.getByRole("button", {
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
          .getByRole("region", { name: "Connections", exact: true })
          .getByRole("status")
          .filter({
            hasText: profile.name + " is connected",
          }),
      ).toBeVisible({ timeout: 30_000 });
    }
    if (scope === "personal") await openService(profile.name);
    else if (profile.kind !== "key") await openService("Company connections");
    await expect(
      actions.getByRole("button", { name: "Check", exact: true }),
    ).toBeVisible();
    await actions.getByRole("button", { name: "Check", exact: true }).click();
    await expect(actions.getByText("It works.", { exact: true })).toBeVisible();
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
    await actions
      .getByRole("button", { name: "Disconnect", exact: true })
      .click();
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
    if (scope === "personal") await openService(profile.name);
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
