import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import {
  agent,
  COLLEAGUE,
  detail,
  MOCK_THREAD_ID,
  setupAgents,
  SHARED,
  refreshAccount,
  storedFile,
} from "./utils/compose-agents";

const copy = enUS.synths;

test("sharing with a colleague says what the colleague gets and shows them in the list of people", async ({
  page,
}) => {
  const state = await setupAgents(page);
  await detail(page, "settings");
  await page
    .getByRole("button", { name: copy.select.share, exact: true })
    .first()
    .click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText(copy.share.givesOne(true), { exact: true }),
  ).toBeVisible();
  await dialog.getByRole("combobox").fill(COLLEAGUE.email);
  await page.getByRole("option", { name: /Alex Rivera/ }).click();
  await dialog
    .getByRole("button", { name: copy.share.shareOnePerson, exact: true })
    .click();
  await expect(
    dialog
      .getByRole("listitem")
      .filter({ hasText: "Alex Rivera" })
      .getByText(copy.share.result.added, { exact: true }),
  ).toBeVisible();
  await dialog
    .getByRole("button", { name: copy.share.done, exact: true })
    .click();
  expect(state.people).toEqual([COLLEAGUE.id]);
  await page
    .getByRole("tabpanel", { name: "Settings" })
    .getByRole("link", { name: /^Shared with/ })
    .click();
  await expect(
    page.getByRole("button", { name: "Remove Alex Rivera" }),
  ).toBeVisible();
});

test("a colleague it is shared with opens a conversation, its files and the library, and changes neither", async ({
  page,
}) => {
  const state = await setupAgents(page, {
    instance: agent(SHARED),
    role: "user",
    messages: [{ type: "ai", id: "output", content: "Here is the report." }],
  });
  state.user.id = "default";
  state.files.push(storedFile("report.txt"));
  state.conversationFiles.push(storedFile("outputs/draft.txt"));
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByRole("textbox").first()).toBeEnabled();
  await refreshAccount(page);
  await detail(page, "files");
  await expect(
    page.getByText("report.txt", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    page.getByText(copy.library.readerNote("Researcher", "Alex Rivera")),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Add", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("link", { name: copy.library.myConversations, exact: true })
    .click();
  await page
    .getByRole("button", { name: "Guide discussion", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Made by Researcher", exact: true }),
  ).toBeVisible();
});

test("a private synth has no list of people and no sharing", async ({
  page,
}) => {
  await setupAgents(page, { instance: agent({ sharing: "private" }) });
  await detail(page, "settings");
  await expect(
    page.getByText(copy.privateNotice("Researcher")).first(),
  ).toBeVisible();
  for (const name of [copy.select.share, copy.handOver.button])
    await expect(page.getByRole("button", { name, exact: true })).toHaveCount(
      0,
    );
});

test("with work in flight the dialog names the work and Apply when idle applies it later", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.idleConflict = true;
  state.instance.activity = {
    ...state.instance.activity,
    assignments: [
      {
        work_id: "c".repeat(32),
        objective: "Review the guide",
        requester_id: COLLEAGUE.id,
        started_at: "2026-10-16T08:00:00Z",
      },
    ],
  };
  await detail(page, "settings");
  await page
    .getByRole("textbox", { name: copy.create.brief, exact: true })
    .fill("Research carefully. Ask before changing files.");
  await page
    .getByRole("button", { name: copy.settings.saveBrief, exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText(/the assignment “Review the guide”/),
  ).toBeVisible();
  await dialog
    .getByRole("button", { name: "Apply when Researcher is idle", exact: true })
    .click();
  state.instance.activity = { ...state.instance.activity, assignments: [] };
  await expect.poll(() => state.lifecycle.length, { timeout: 15000 }).toBe(2);
  expect(state.lifecycle[1]).toEqual(state.lifecycle[0]);
  expect(state.brief).toBe("Research carefully. Ask before changing files.");
});
