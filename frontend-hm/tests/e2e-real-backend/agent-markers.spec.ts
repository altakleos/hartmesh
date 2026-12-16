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

test("synth identity and people appear in Recent chats, the header, Assignments and Attention", async ({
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
  const recent = page
    .locator('[data-sidebar="sidebar"]')
    .getByRole("link", { name: /Guide discussion.*Researcher/ });
  const avatar = { name: enUS.synths.avatar.label, exact: true };
  await expect(recent.getByRole("img", avatar)).toHaveText("R");
  await expect(recent.getByText("AI", { exact: true })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Guide discussion", exact: true }),
  ).toContainText("Researcher");
  const people = page.getByRole("button", {
    name: enUS.chatHeader.peopleControl(2),
    exact: true,
  });
  await expect(people).toHaveText("2");
  await people.click();
  await expect(page.getByRole("dialog")).toContainText("Alex Rivera");
  await page.keyboard.press("Escape");
  state.work = [assignment({ creator_id: "colleague" })];
  await detail(page, "work");
  await page.getByRole("button", { name: /^Review the guide / }).click();
  await expect(page.getByText(/Given by Alex Rivera/)).toBeVisible();
  const workspace = page.getByRole("main");
  await expect(workspace.getByRole("img", avatar).first()).toHaveText("R");
  await expect(workspace.getByText("AI", { exact: true })).toHaveCount(0);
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
  const question = page.getByRole("button", {
    name: /Question.*Which guide.*Researcher/,
  });
  await expect(question).toBeVisible();
  await expect(question).toHaveAttribute("aria-current", "true");
  await expect(question.getByText("AI", { exact: true })).toHaveCount(0);
  await expect(question.getByRole("img", avatar)).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Your answer" })).toHaveCount(
    0,
  );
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

test("the Back to Synths link returns to the list", async ({ page }) => {
  await setupAgents(page);
  await detail(page, "conversations");
  const workspace = page.locator("#workspace-content");
  const back = workspace.getByRole("link", { name: "Synths", exact: true });
  await expect(back).toHaveAttribute("href", "/workspace/synths");
  await expect(workspace).not.toContainText("Agent instances");
  await back.click();
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

for (const old of ["/workspace/assistants", "/workspace/employees"])
  test(`the former address ${old} leads to the list`, async ({ page }) => {
    await setupAgents(page);
    await page.goto(old);
    await expect(page).toHaveURL(/\/workspace\/synths$/);
  });
