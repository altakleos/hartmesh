import { writeFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

import { browserProfiles, fixtureURL, routeApproval } from "./provider";

const sampleJourneys = [
  ["sample-board", "company"],
  ["sample-board", "personal"],
  ["sample-calendar", "company"],
  ["sample-calendar", "personal"],
  ["sample-crm", "company"],
  ["sample-crm", "personal"],
  ["sample-desk", "personal"],
  ["sample-docs", "company"],
  ["sample-docs", "personal"],
  ["sample-mail", "company"],
  ["sample-mail", "personal"],
  ["sample-notes", "company"],
  ["sample-notes", "personal"],
  ["sample-pay", "company"],
  ["sample-reach", "company"],
] as const;
const evidence = process.env.CONNECTION_CANDIDATE_EVIDENCE;
const journeys = evidence
  ? ([
      ["sign-in", "company"],
      ["key", "company"],
    ] as const)
  : sampleJourneys;

for (const [selection, scope] of journeys) {
  const title = evidence
    ? `Company ${selection} lifecycle in Settings`
    : `${selection} connects, checks and disconnects a ${scope} account in Settings`;
  test(title, async ({ page, baseURL, request }) => {
    const fixture = await browserProfiles(request);
    const identifier =
      evidence && (selection === "sign-in" || selection === "key")
        ? fixture.proof[selection]
        : selection;
    if (!identifier || !fixture.profiles[identifier]) {
      throw new Error("Browser fixture did not supply the selected profile.");
    }
    const profile = fixture.profiles[identifier];
    mockLangGraphAPI(page);
    await page.route("**/api/mcp/config", (route) =>
      route.fulfill({ json: { mcp_servers: {} } }),
    );
    await routeApproval(page, request, baseURL!);
    await page.goto("/workspace/chats/new?settings=connections");
    // The company's list is a page inside Settings.
    const company = page.locator('[data-connections-page="company"]');
    const openService = (name: string) =>
      page.getByRole("button", { name, exact: true }).click();
    const actions = page.getByRole("dialog", {
      name: profile.name,
      exact: true,
    });
    const companyRow = company
      .getByRole("listitem")
      .filter({ has: page.getByText(profile.name, { exact: true }) });
    if (scope === "company") await openService("Company connections");
    else await openService(profile.name);
    const connect = (scope === "company" ? companyRow : actions).getByRole(
      "button",
      {
        name:
          scope === "personal"
            ? "Connect"
            : profile.kind === "key"
              ? "Enter key: " + profile.name
              : "Connect for the company: " + profile.name,
        exact: true,
      },
    );
    await connect.click();
    const modal = page.getByRole("dialog", {
      name: new RegExp("Connect " + profile.name + " for the company"),
    });
    if (profile.kind === "key") {
      for (const field of profile.keys) {
        await modal.getByLabel(field.label).fill(field.value);
      }
      await modal.getByRole("button", { name: "Save and check" }).click();
    } else if (scope === "company") {
      await modal
        .getByRole("button", { name: "Continue to " + profile.name })
        .click();
    }
    // The company's page is shown again, and says it itself.
    if (scope === "company")
      await expect(page).toHaveURL(/[?&]connections_page=company(&|$)/);
    await expect(
      (scope === "company"
        ? company
        : page.getByRole("region", { name: "Connections", exact: true })
      )
        .getByRole("status")
        .filter({
          hasText: profile.name + " is connected",
        }),
    ).toBeVisible({ timeout: 30_000 });
    if (scope === "personal") await openService(profile.name);
    else
      await companyRow
        .getByRole("button", { name: "Details: " + profile.name, exact: true })
        .click();
    await expect(
      actions.getByRole("button", { name: "Check", exact: true }),
    ).toBeVisible();
    const checkURL = new URL(`/api/connections/${profile.id}/check`, baseURL);
    checkURL.searchParams.set("scope", scope);
    const [checkResponse] = await Promise.all([
      page.waitForResponse(
        (response) =>
          response.request().method() === "POST" &&
          response.url() === checkURL.href,
      ),
      actions.getByRole("button", { name: "Check", exact: true }).click(),
    ]);
    expect(checkResponse.status()).toBe(200);
    await expect(actions.getByText("It works.", { exact: true })).toBeVisible();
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
        tool: profile.tool,
      });
    }
    await actions
      .getByRole("button", { name: "Disconnect", exact: true })
      .click();
    const confirmation = page.getByRole("dialog", { name: /Disconnect/ });
    await expect(confirmation).toBeVisible();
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
    expect(await deletion.json()).toEqual({
      revoked: profile.revokes ? true : null,
    });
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
