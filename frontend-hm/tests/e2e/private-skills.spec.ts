import { expect, type Page, test } from "@playwright/test";

import { isSkillsCollection, mockLangGraphAPI } from "./utils/mock-api";

const source = {
  source_id: "integrations:provider/office/helper",
  name: "helper",
  category: "integrations",
  enabled: true,
};

async function refreshBrowserSession(page: Page) {
  // The mocked suite begins with a synthetic server-rendered user. Let the
  // mounted auth provider fetch the browser's fixture identity on tab focus.
  await expect(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
  await Promise.all([
    page.waitForResponse(
      (response) => new URL(response.url()).pathname === "/api/v1/auth/me",
    ),
    page.evaluate(() => document.dispatchEvent(new Event("visibilitychange"))),
  ]);
}

for (const role of ["admin", "user"] as const) {
  test(`bundled public skill switch for a signed-in ${role}`, async ({
    page,
  }) => {
    const skill = {
      name: "bundled-skill",
      description: "Bundled workflow",
      category: "public",
      enabled: true,
    };
    mockLangGraphAPI(page, { skills: [skill] });
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: `signed-in-${role}`,
          email: `${role}@example.test`,
          system_role: role,
          needs_setup: false,
        },
      }),
    );
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          ui: { profile: "business", starters: [] },
          customer_administration: { local_skill_management: role === "user" },
        },
      }),
    );
    const writes: boolean[] = [];
    await page.route(
      (url) => url.pathname === "/api/skills/bundled-skill",
      async (route) => {
        expect(route.request().method()).toBe("PUT");
        expect(new URL(route.request().url()).search).toBe("?scope=public");
        const body: { enabled: boolean } = route.request().postDataJSON();
        writes.push(body.enabled);
        skill.enabled = body.enabled;
        await route.fulfill({ json: skill });
      },
    );

    const settingsCatalog = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        isSkillsCollection(url) &&
        url.searchParams.get("include_public_baselines") === "true"
      );
    });
    await page.goto("/workspace/chats/new?settings=skills");
    expect((await settingsCatalog).ok()).toBe(true);
    const settings = page.getByRole("dialog", { name: "Settings" });
    const toggle = settings.getByRole("switch", {
      name: "bundled-skill (Bundled public skill)",
    });
    await expect(
      settings.getByText(/everyone in this deployment/),
    ).toBeVisible();
    await refreshBrowserSession(page);
    await expect(toggle).toBeChecked();
    if (role === "user") {
      await expect(
        settings.getByRole("button", { name: "Tools", exact: true }),
      ).toHaveCount(0);
      await expect(
        settings.getByRole("button", { name: "Copy provided skill" }),
      ).toBeVisible();
      await expect(toggle).toBeDisabled();
      expect(writes).toEqual([]);
      return;
    }
    await expect(toggle).toBeEnabled();
    await toggle.click();
    await expect(toggle).not.toBeChecked();
    await toggle.click();
    await expect(toggle).toBeChecked();
    expect(writes).toEqual([false, true]);
  });
}

test("delegated ordinary owner copies a provided skill and sees private provenance", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "owner-a",
        email: "owner@example.test",
        system_role: "user",
        needs_setup: false,
      },
    }),
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        ui: { profile: "business", starters: [] },
        customer_administration: { local_skill_management: true },
      },
    }),
  );
  let copied = false;
  await page.route(isSkillsCollection, (route) =>
    route.fulfill({
      json: {
        skills: [
          {
            name: "helper",
            description: "Provided workflow",
            category: "integrations",
            enabled: true,
          },
          ...(copied
            ? [
                {
                  name: "helper-private",
                  description: "Owner workflow",
                  category: "custom",
                  enabled: true,
                  editable: true,
                  origin: {
                    ...source,
                    source_name: "helper",
                    source_category: "integrations",
                    revision: "a".repeat(64),
                  },
                },
              ]
            : []),
        ],
      },
    }),
  );
  await page.route("**/api/skills/clone-sources", (route) =>
    route.fulfill({ json: { sources: [source] } }),
  );
  await page.route("**/api/skills/clone-preview", (route) =>
    route.fulfill({
      json: {
        ...source,
        revision: "a".repeat(64),
        can_export: true,
        file_count: 2,
        total_bytes: 40,
      },
    }),
  );
  let body: unknown;
  await page.route("**/api/skills/clone", async (route) => {
    body = route.request().postDataJSON();
    copied = true;
    await route.fulfill({
      json: {
        success: true,
        skill_name: "helper-private",
        message: "Private copy created.",
      },
    });
  });
  await page.goto("/workspace/chats/new?settings=skills");
  const settings = page.getByRole("dialog", { name: "Settings" });
  await refreshBrowserSession(page);
  await expect(
    settings.getByRole("button", { name: "Tools", exact: true }),
  ).toHaveCount(0);
  await settings.getByRole("button", { name: "Copy provided skill" }).click();
  const clone = page.getByRole("dialog", {
    name: "Create a private skill copy",
  });
  await clone
    .getByRole("combobox", { name: "Provided skill", exact: true })
    .selectOption(source.source_id);
  await expect(clone.getByLabel("Private name")).toHaveValue("helper-private");
  await expect(
    clone.getByRole("button", { name: "Create private copy" }),
  ).toBeEnabled();
  await clone.getByRole("button", { name: "Create private copy" }).click();
  await expect(clone).toBeHidden();
  expect(body).toEqual({
    source_id: source.source_id,
    name: "helper-private",
    expected_revision: "a".repeat(64),
    allow_baseline_override: false,
  });
  await settings.getByRole("tab", { name: "Private", exact: true }).click();
  await expect(settings.getByText(/Private copy of helper/)).toBeVisible();
});

test("same-name copy requires consent and preserves a conflict for the owner", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        ui: { profile: "developer", starters: [] },
        customer_administration: { local_skill_management: true },
      },
    }),
  );
  await page.route("**/api/skills/clone-sources", (route) =>
    route.fulfill({ json: { sources: [source] } }),
  );
  await page.route("**/api/skills/clone-preview", (route) =>
    route.fulfill({
      json: {
        ...source,
        revision: "b".repeat(64),
        can_export: true,
        file_count: 2,
        total_bytes: 40,
      },
    }),
  );
  let body: unknown;
  await page.route("**/api/skills/clone", async (route) => {
    body = route.request().postDataJSON();
    await route.fulfill({
      status: 409,
      json: { detail: "Private skill already exists." },
    });
  });
  await page.goto("/workspace/chats/new?settings=skills");
  await page.getByRole("button", { name: "Copy provided skill" }).click();
  const clone = page.getByRole("dialog", {
    name: "Create a private skill copy",
  });
  await clone
    .getByRole("combobox", { name: "Provided skill", exact: true })
    .selectOption(source.source_id);
  await clone.getByLabel("Private name").fill("helper");
  await expect(
    clone.getByRole("button", { name: "Create private copy" }),
  ).toBeDisabled();
  await clone
    .getByLabel("Override the provided name in my workspace", { exact: true })
    .check();
  await clone.getByRole("button", { name: "Create private copy" }).click();
  await expect(clone.getByRole("alert")).toHaveText(
    "Private skill already exists.",
  );
  expect(body).toEqual({
    source_id: source.source_id,
    name: "helper",
    expected_revision: "b".repeat(64),
    allow_baseline_override: true,
  });
});
