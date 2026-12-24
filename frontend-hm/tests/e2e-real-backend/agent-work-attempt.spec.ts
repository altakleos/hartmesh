import { expect, test } from "@playwright/test";

import { inputRequest } from "../fixtures/attention";

import {
  assignment,
  detail,
  MOCK_THREAD_ID,
  NOW,
  setupAgents,
  WORK_ID,
} from "./utils/compose-agents";
const attempt = {
  id: "f".repeat(32),
  status: "running" as const,
  thread_id: MOCK_THREAD_ID,
  run_id: "run",
  requester_id: "default",
  workspace: "ready" as const,
};

for (const elapsed of [0, 31_000]) {
  test(`shows starting and running work, Stop and Stopped after ${elapsed} ms`, async ({
    page,
  }) => {
    await page.clock.setFixedTime(new Date(Date.parse(NOW) + elapsed));
    const state = await setupAgents(page);
    state.work = [
      assignment({
        attempt: { ...attempt, status: "starting", workspace: "starting" },
      }),
    ];
    await detail(page, "work");
    await page.getByRole("button", { name: /^Review the guide / }).click();
    await expect(
      page
        .getByRole("region", { name: "Researcher's work", exact: true })
        .getByText("Researcher is working on this.", { exact: true }),
    ).toBeVisible();
    state.work[0]!.attempt = { ...attempt, started_at: NOW };
    await expect(
      page.getByText(/Researcher is working on this. Started at .+ by you\./),
    ).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await expect(
      page.getByRole("dialog").getByText(/Stop Researcher working on this/),
    ).toBeVisible();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Stop now", exact: true })
      .click();
    await expect(
      page.getByText("Stopped. Press Resume to continue.", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Resume", exact: true }),
    ).toBeEnabled();
  });
}

test("shows Interrupted with its reason and Resume", async ({ page }) => {
  const state = await setupAgents(page);
  state.work = [
    assignment({
      attempt: {
        ...attempt,
        status: "cancelled",
        contained: { reason: "container-absent", at: NOW },
      },
    }),
  ];
  await detail(page, "work");
  await page.getByRole("button", { name: /^Review the guide / }).click();
  await expect(
    page.getByRole("region", { name: "Researcher's work" }),
  ).toBeVisible();
  await expect(
    page.getByText(/Researcher's workspace stopped unexpectedly/),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Resume", exact: true }),
  ).toBeEnabled();
});

test("a second assignment shows the limit and what is running", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.work = [assignment()];
  state.capacity = {
    max: 1,
    in_use: 1,
    running: [
      {
        instance_id: "1".repeat(32),
        instance_name: "Archivist",
        work_id: "2".repeat(32),
        objective: "Organize references",
        requester_id: "colleague",
        started_at: NOW,
      },
    ],
  };
  await detail(page, "work");
  await page.getByRole("button", { name: /^Review the guide / }).click();
  await expect(
    page.getByRole("button", { name: "Work on this", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByText(/Another assignment is running, and only one can run/),
  ).toBeVisible();
  await expect(
    page.getByText(
      /Archivist is working on “Organize references”.*Alex Rivera/,
    ),
  ).toBeVisible();
  expect(state.runs).toBe(0);
});

test("the conversation of an assignment whose command met a blocked site shows the denied line and never the card", async ({
  page,
}) => {
  await setupAgents(page, {
    messages: [
      {
        type: "ai",
        id: "call",
        content: "",
        tool_calls: [
          { id: "call-site", name: "bash", args: { command: "read site" } },
        ],
      },
      {
        type: "tool",
        id: "result",
        tool_call_id: "call-site",
        name: "bash",
        content: "Denied",
        artifact: {
          sandbox_network_denied: { host: "example.test", port: 443 },
        },
      },
      { type: "ai", id: "final", content: "A source could not be reached." },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(
    page
      .getByTestId("network-denials")
      .getByText(/Researcher could not reach example.test/),
  ).toBeVisible();
  await expect(
    page.getByText("A site is blocked", { exact: true }),
  ).toHaveCount(0);
});

test("after a brief was applied, Resume is absent with its sentence until the owner confirms the assignment", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.work = [
    assignment({
      needs_mandate_reconciliation: true,
      attempt: { ...attempt, status: "cancelled" },
    }),
  ];
  await detail(page, "work");
  await page.getByRole("button", { name: /^Review the guide / }).click();
  await expect(
    page.getByRole("button", { name: "Resume", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByText(
      /Researcher's instructions changed after this assignment was saved/,
    ),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Confirm it still fits", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog
    .getByLabel("A note", { exact: true })
    .fill("The assignment still fits the updated brief.");
  await dialog
    .getByRole("button", { name: "Confirm it still fits", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Resume", exact: true }),
  ).toBeEnabled();
  expect(state.runs).toBe(0);
});

test("an assignment whose synth asked a question names the question, and the question is in Attention", async ({
  page,
}) => {
  const state = await setupAgents(page);
  const requestId = "e".repeat(32),
    question = "Which reference should I use?";
  state.work = [
    assignment({
      status: "blocked",
      human_input_request_id: requestId,
      blocker: { id: requestId, revision: 1, kind: "information", question },
      attempt: { ...attempt, status: "succeeded" },
    }),
  ];
  state.humanInputs = [
    inputRequest({
      id: requestId,
      instance_id: state.instance.id,
      work_id: WORK_ID,
      question,
      creator_id: "agent:" + state.instance.id,
    }),
  ];
  await detail(page, "work");
  await page.getByRole("button", { name: /^Review the guide / }).click();
  await expect(
    page.getByRole("button", {
      name: /^Review the guide Asks a question/,
    }),
  ).toBeVisible();
  await expect(page.getByText(question, { exact: true }).first()).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Researcher asks" }),
  ).toBeVisible();
  await expect(
    page.getByText(/stopped without reporting a result or asking a question/),
  ).toHaveCount(0);
  await page.goto("/workspace/attention");
  await expect(
    page.getByRole("button", {
      name: /Question.*Which reference should I use\?.*Researcher/,
    }),
  ).toBeVisible();
});
