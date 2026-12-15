import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";

import {
  agent,
  detail,
  MOCK_THREAD_ID,
  setupAgents,
  storedFile,
} from "./utils/compose-agents";
const file = {
  name: "note.txt",
  mimeType: "text/plain",
  buffer: Buffer.from("notes"),
};
const copy = enUS.synths;

test("a file from the composer and from the library is saved at once with no waiting state", async ({
  page,
}) => {
  const state = await setupAgents(page);
  for (const location of ["chat", "files"]) {
    let release!: () => void;
    state.uploadGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    if (location === "chat")
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    else await detail(page, "files");
    await page.locator('input[type="file"]').first().setInputFiles(file);
    await expect(page.getByText(/Uploading…/).first()).toBeVisible();
    release();
    if (location === "files")
      await expect(
        page.getByText("Saved in Researcher's files", { exact: true }).first(),
      ).toBeVisible();
    else await expect(page.getByText(/Uploading…/)).toHaveCount(0);
    await expect(page.locator("body")).not.toContainText(
      /waiting for.*workspace/i,
    );
  }
  expect(state.writes).toHaveLength(2);
  expect(state.writes[0]!.path).toContain(`/conversations/${MOCK_THREAD_ID}/`);
  expect(state.writes[1]!.path).toContain("/home/operations/content");
  expect(state.writes.every((w) => !!w.operation)).toBe(true);
  expect(state.runs).toBe(0);
  expect(state.executionStarts).toEqual([]);
});

test("a library file says who put it there, and a conversation's file is saved to the library after asking", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.files.push(storedFile("report.txt"));
  state.conversationFiles.push(storedFile("draft.txt"));
  await detail(page, "files");
  await expect(page.getByText(/Made by Researcher · /)).toBeVisible();
  await page
    .getByRole("link", { name: copy.library.myConversations, exact: true })
    .click();
  await page
    .getByRole("button", { name: "Guide discussion", exact: true })
    .click();
  await page.getByRole("button", { name: "draft.txt", exact: true }).click();
  await page.locator("[data-file-more]").click();
  await page
    .getByRole("button", { name: copy.library.saveLibrary, exact: true })
    .click();
  const dialog = page.getByRole("dialog", {
    name: copy.files.saveTitle("draft.txt", "Researcher"),
  });
  await expect(
    dialog.getByText(copy.files.saveTitle("draft.txt", "Researcher")),
  ).toBeVisible();
  expect(state.saved).toEqual([]);
  await dialog
    .getByRole("button", { name: copy.files.saveToLibrary, exact: true })
    .click();
  await expect(page.getByText(copy.files.saved("draft.txt"))).toBeVisible();
  expect(state.saved).toEqual([{ path: "draft.txt" }]);
  await page.getByRole("button", { name: "Close this file" }).click();
  await page
    .getByRole("link", { name: copy.library.switch, exact: true })
    .click();
  await expect(
    page.getByRole("link", { name: "draft.txt", exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/Saved by you · /i)).toBeVisible();
});

test("while the earlier files are being moved the owner accepts a pending change and the list comes back", async ({
  page,
}) => {
  const state = await setupAgents(page, {
    instance: agent({ before_upgrade: true }),
  });
  state.files.push(storedFile("report.txt"));
  state.recovery = [
    {
      operation_id: "d".repeat(32),
      generation: 1,
      action: "write",
      path: "outputs/report.txt",
      place: "before-upgrade",
      created_at: "2026-10-16T08:00:00Z",
    },
  ];
  let moving = true;
  await page.route("**/api/file-browser/v1/agents/*/folder?**", (route) =>
    moving
      ? route.fulfill({ status: 409, json: { reason: "storage-busy" } })
      : route.fallback(),
  );
  await detail(page, "files");
  await expect(
    page.getByText(enUS.agentInstances.filesBusy("Researcher")),
  ).toBeVisible();
  const accept = {
    name: enUS.agentInstances.files.recovery.accept,
    exact: true,
  };
  await page.getByRole("button", accept).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", accept)).toBeDisabled();
  await dialog.getByRole("checkbox").check();
  moving = false;
  await dialog.getByRole("button", accept).click();
  await expect(
    page.getByRole("link", { name: "report.txt", exact: true }),
  ).toBeVisible();
  expect(state.recovery).toEqual([]);
});

test("files that are full and a file that is too large show their sentences", async ({
  page,
}) => {
  const state = await setupAgents(page);
  for (const refusal of ["files-full", "file-too-large"] as const) {
    state.uploadRefusal = refusal;
    for (const location of ["chat", "files"]) {
      if (location === "chat")
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      else await detail(page, "files");
      await page.locator('input[type="file"]').first().setInputFiles(file);
      await expect(
        page
          .getByText(
            refusal === "files-full"
              ? /Researcher's files are full/
              : /note.txt is larger than/,
          )
          .first(),
      ).toBeVisible();
      await expect(page.locator("body")).not.toContainText(
        "PRIVATE DIAGNOSTIC",
      );
      await expect(page.locator("body")).not.toContainText(
        /available bytes|quota|capacity/i,
      );
      if (refusal === "files-full")
        await expect(page.locator("body")).not.toContainText(
          /\b(?:GiB|MiB|GB|MB)\b/,
        );
    }
  }
});

test("the no-start observer detects chat runs, Work activation and workspace prewarm", async ({
  page,
}) => {
  const state = await setupAgents(page);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByRole("textbox").first()).toBeEnabled();
  const paths = [
    `/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`,
    `/api/agent-instances/${state.instance.id}/work/${"c".repeat(32)}/activate`,
    `/api/threads/${MOCK_THREAD_ID}/workspace/prewarm`,
  ];
  for (const path of paths) {
    // Exercise the actual request observer without starting backend work.
    await page.route(`**${path}`, (route) =>
      route.fulfill({ json: { fixture: true } }),
    );
    await page.evaluate(async (target) => {
      await fetch(target, { method: "POST" });
    }, path);
  }
  expect(state.executionStarts.map((request) => request.path)).toEqual(paths);
});
