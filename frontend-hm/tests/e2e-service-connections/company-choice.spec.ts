import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

import { browserProfiles, fixtureURL, routeApproval } from "./provider";

test.beforeEach(async ({ request }) => {
  await request.post(fixtureURL + "/fixture/choices?open=true");
});
test.afterEach(async ({ request }) => {
  for (const service of ["sample-mail", "sample-pay"])
    await request.delete(
      `${fixtureURL}/api/connections/${service}?scope=company`,
    );
  await request.post(fixtureURL + "/fixture/choices?open=false");
});

/** Opens the list of the company's connections, with one service's row and what the server has saved for it. */
async function company(page: Page, service: string, name: string) {
  mockLangGraphAPI(page);
  await page.route("**/api/mcp/config", (route) =>
    route.fulfill({ json: { mcp_servers: {} } }),
  );
  await page.goto("/workspace/chats/new?settings=connections");
  await page
    .getByRole("button", { name: "Company connections", exact: true })
    .click();
  const list = page.locator('[data-connections-page="company"]');
  return {
    list,
    row: list
      .getByRole("listitem")
      .filter({ has: page.getByText(name, { exact: true }) }),
    saved: async () => {
      const read = await page.request.get(fixtureURL + "/api/connections");
      const { services } = (await read.json()) as {
        services: { service_id: string; company: { choice: string } | null }[];
      };
      return services.find((row) => row.service_id === service)?.company
        ?.choice;
    },
  };
}

test("what the company's account may be used for is saved with the sign-in, and changed", async ({
  page,
  request,
  baseURL,
}) => {
  await routeApproval(page, request, baseURL!);
  const { list, row, saved } = await company(
    page,
    "sample-mail",
    "Sample Mail",
  );
  await row
    .getByRole("button", { name: "Connect for the company: Sample Mail" })
    .click();
  const question = page.getByRole("dialog");
  await expect(question.getByRole("radio", { name: "Limited" })).toBeChecked();
  await question.getByRole("radio", { name: "Everything" }).check();
  await question
    .getByRole("button", { name: "Continue to Sample Mail" })
    .click();
  await expect(
    list.getByRole("status").filter({ hasText: "It is set to “Everything”." }),
  ).toBeVisible({ timeout: 30_000 });
  await expect(row).toContainText("Everything");
  expect(await saved()).toBe("with");

  await row.getByRole("button", { name: "Details: Sample Mail" }).click();
  await page.getByRole("button", { name: "Change what it may do" }).click();
  const window = page.getByRole("dialog", {
    name: "Sample Mail for the company",
  });
  await window.getByRole("radio", { name: "Limited" }).check();
  await window.getByRole("button", { name: "Save" }).click();
  await expect(window).toHaveCount(0);
  await expect(page.getByRole("dialog")).toContainText(
    "What it may do: Limited",
  );
  expect(await saved()).toBe("without");
});

test("a new sign-in keeps the company's choice, and a stricter one says how many synths lose something", async ({
  page,
  request,
  baseURL,
}) => {
  await routeApproval(page, request, baseURL!);
  const first = await company(page, "sample-mail", "Sample Mail");
  await first.row
    .getByRole("button", { name: "Connect for the company: Sample Mail" })
    .click();
  await page.getByRole("radio", { name: "Everything" }).check();
  await page.getByRole("button", { name: "Continue to Sample Mail" }).click();
  await expect(first.row).toContainText("Everything", { timeout: 30_000 });
  const account = fixtureURL + "/fixture/company/sample-mail";
  await request.post(account + "?everything=2&limited=1&refused=true");

  const { list, row, saved } = await company(
    page,
    "sample-mail",
    "Sample Mail",
  );
  await row.getByRole("button", { name: /^Reconnect/ }).click();
  const again = page.getByRole("dialog");
  await expect(again).toContainText("It stays set to “Everything”.");
  await expect(again.getByRole("radio")).toHaveCount(0);
  await again.getByRole("button", { name: "Continue to Sample Mail" }).click();
  await expect(
    list.getByRole("status").filter({ hasText: "Sample Mail is connected" }),
  ).toBeVisible({ timeout: 30_000 });
  expect(await saved()).toBe("with");

  await row.getByRole("button", { name: "Details: Sample Mail" }).click();
  await page.getByRole("button", { name: "Change what it may do" }).click();
  const window = page.getByRole("dialog", {
    name: "Sample Mail for the company",
  });
  const losing = window.getByText(
    /2 shared synths can do more today and then no longer can\./,
  );
  await expect(window.getByRole("radio", { name: "Everything" })).toBeChecked();
  await expect(losing).toHaveCount(0);
  await window.getByRole("radio", { name: "Limited" }).check();
  await expect(losing).toBeVisible();
  await window.getByRole("button", { name: "Save" }).click();
  await expect(window).toHaveCount(0);
  expect(await saved()).toBe("without");
});

test("what the company's account may be used for is saved with a key", async ({
  page,
  request,
}) => {
  const { keys } = (await browserProfiles(request)).profiles["sample-pay"]!;
  for (const [name, choice] of [
    ["Everything", "with"],
    ["Limited", "without"],
  ] as const) {
    const { row, saved } = await company(page, "sample-pay", "Sample Pay");
    await row.getByRole("button", { name: "Enter key: Sample Pay" }).click();
    const window = page.getByRole("dialog");
    await window.getByRole("radio", { name }).check();
    for (const field of keys)
      await window.getByLabel(field.label).fill(field.value);
    await window.getByRole("button", { name: "Save and check" }).click();
    await expect(
      page.getByRole("status").filter({ hasText: `It is set to “${name}”.` }),
    ).toBeVisible();
    await expect(row).toContainText(name);
    expect(await saved()).toBe(choice);
    await request.delete(
      fixtureURL + "/api/connections/sample-pay?scope=company",
    );
  }
});
