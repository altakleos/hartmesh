import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import { AGENT_ID, setupAgents } from "./utils/compose-agents";

const copy = enUS.synths.list;
const creation = (page: Page) =>
  page.getByRole("button", { name: copy.new, exact: true });

test("the list says how many synths the person owns and no screen shows a size", async ({
  page,
}) => {
  await setupAgents(page);
  await page.goto("/workspace/synths");
  await expect(page.getByText(copy.allowance(1, 3))).toBeVisible();
  await expect(creation(page)).toBeEnabled();
  await creation(page).click();
  await expect(page).toHaveURL(/\/workspace\/synths\/new$/);
  await expect(
    page.getByRole("heading", { name: "New synth", level: 1 }),
  ).toBeVisible();
  await expect(page.locator("body")).not.toContainText(
    /\b(?:GiB|MiB|GB|MB|bytes)\b/,
  );
});

test("the list says why nothing can be created, and that synths are not offered at a count of 0", async ({
  page,
}) => {
  const state = await setupAgents(page);
  const counts = state.feature.agent_instances!.synths!;
  counts.per_user = 1;
  await page.goto("/workspace/synths");
  await expect(creation(page)).toBeDisabled();
  counts.per_user = 3;
  counts.allowed = 0;
  await page.reload();
  await expect(
    page.getByText(enUS.sidebar.synthsOff, { exact: true }).first(),
  ).toBeVisible();
});

test("a reload during a creation shows Finish setting up, which completes it", async ({
  page,
}) => {
  const state = await setupAgents(page, { empty: true });
  state.unfinished = [
    {
      id: AGENT_ID,
      name: "Researcher",
      created_at: "2026-10-16T08:00:00Z",
    },
  ];
  const remembered = {
    creation_id: "f".repeat(32),
    name: "Researcher",
    sharing: "private",
    brief: "Research carefully.",
  };
  await page.addInitScript(
    (value) =>
      localStorage.setItem(
        "deerflow.agent-instances.unfinished.default",
        JSON.stringify(value),
      ),
    remembered,
  );
  await page.goto("/workspace/synths");
  await page.reload();
  await page
    .getByRole("button", { name: "Finish setting up", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Researcher is ready" }),
  ).toBeVisible();
  expect(state.creations).toEqual([remembered]);
});
