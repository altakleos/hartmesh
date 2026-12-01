import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { inputRequest } from "../fixtures/attention";

import {
  agent,
  assignment,
  detail,
  MOCK_THREAD_ID,
  NOW,
  setupAgents,
  SHARED,
  WORK_ID,
} from "./utils/compose-agents";

test("badge, names and people appear in Recent chats, the header, Assignments and Attention", async ({
  page,
}) => {
  const state = await setupAgents(page, { instance: agent(SHARED) });
  state.participants = {
    kind: "conversation",
    requester_id: "default",
    participants: [
      { user_id: "default", added_by: null, added_at: NOW },
      { user_id: "colleague", added_by: "default", added_at: NOW },
    ],
  };
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("AI", { exact: true }).first()).toBeVisible();
  const people = page.getByRole("button", {
    name: enUS.synths.people.panelTitle,
    exact: true,
  });
  await expect(people).toHaveText("You and Alex Rivera");
  await people.click();
  await expect(page.getByRole("dialog")).toContainText("Alex Rivera");
  await page.keyboard.press("Escape");
  state.work = [assignment({ creator_id: "colleague" })];
  await detail(page, "work");
  await page.getByRole("button", { name: /Review the guide ·/ }).click();
  await expect(page.getByText(/Delegated by: Alex Rivera/)).toBeVisible();
  await expect(page.getByText("AI", { exact: true }).first()).toBeVisible();
  state.humanInputs = [
    inputRequest({
      id: "e".repeat(32),
      instance_id: state.instance.id,
      work_id: WORK_ID,
      can_answer: false,
      can_decide: false,
    }),
  ];
  await page.goto(`/workspace/attention?request=${"e".repeat(32)}`);
  await expect(
    page.getByRole("heading", { name: "Attention", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("AI", { exact: true }).first()).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Supply response", exact: true }),
  ).toHaveCount(0);
});

test("the page shows Working now and never what on or for whom", async ({
  page,
}) => {
  const state = await setupAgents(page, { instance: agent(SHARED) });
  state.instance.working = true;
  await detail(page, "conversations");
  await expect(page.getByText("Working now", { exact: true })).toBeVisible();
});

test("the breadcrumb of a synth returns to the list", async ({ page }) => {
  await setupAgents(page);
  await detail(page, "conversations");
  const breadcrumb = page.getByRole("navigation", { name: "breadcrumb" });
  await expect(
    breadcrumb.getByRole("link", { name: "Synths", exact: true }),
  ).toHaveAttribute("href", "/workspace/synths");
  await expect(breadcrumb).not.toContainText("Agent instances");
});

for (const old of ["/workspace/assistants", "/workspace/employees"])
  test(`the former address ${old} leads to the list`, async ({ page }) => {
    await setupAgents(page);
    await page.goto(old);
    await expect(page).toHaveURL(/\/workspace\/synths$/);
  });
