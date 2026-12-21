import { expect, test, type Page, type Locator } from "@playwright/test";

import { chatModelsEn } from "../../src/core/i18n/locales/chat-models-en";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const url = "/workspace/chats/" + MOCK_THREAD_ID;
const task = {
  id: "warehouse",
  thread_id: MOCK_THREAD_ID,
  title: "Daily shipping",
  prompt: "List the outgoing deliveries.\nGroup by route.",
  schedule_type: "cron",
  schedule_spec: { cron: "0 7 * * *" },
  timezone: "America/Denver",
  status: "enabled",
  next_run_at: null,
  last_run_at: null,
  last_run_id: null,
  last_error: null,
  run_count: 1,
  created_at: "2024-01-01T00:00:00Z",
  updated_at: "2024-01-01T00:00:00Z",
} as const;
function launch(id: string) {
  return {
    type: "human",
    id,
    content: "Internal launch envelope",
    additional_kwargs: {
      deerflow_scheduled_origin: {
        task_id: task.id,
        task_run_id: id,
        trigger: "scheduled",
        scheduled_for: "2024-01-10T14:00:00Z",
        timezone: task.timezone,
        task_title: task.title,
        instructions: task.prompt,
      },
    },
  };
}
test("one task failure notice with or without a recent run @phone @file-dock", async ({
  page,
}) => {
  const failure = (id: string) => ({
    id,
    type: "ai",
    content: "Untranslated failure",
    additional_kwargs: {
      error_reason: "did_not_answer",
      error_type: "model_failure",
    },
  });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: task.title,
        metadata: { deerflow_origin: { kind: "schedule" } },
        messages: [
          launch("older"),
          failure("a"),
          launch("recent"),
          failure("b"),
        ],
      },
    ],
  });
  await page.route("**/api/scheduled-tasks/warehouse/runs?*", (route) =>
    route.fulfill({
      json: [
        {
          id: "recent",
          status: "failed",
          error: "model unavailable during task",
        },
      ],
    }),
  );
  await page.goto(url);
  await expect(page.getByText(chatModelsEn.scheduledFailure)).toHaveCount(2);
  await expect(page.getByText(chatModelsEn.unanswered)).toHaveCount(0);
  await expect(
    page.getByText(/Untranslated failure|Something went wrong/),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Send again", exact: true }),
  ).toHaveCount(0);
});

async function activate(page: Page, target: Locator) {
  await expect(target).toBeVisible();
  await target.evaluate((element) => {
    if (element instanceof HTMLElement) element.focus({ preventScroll: true });
  });
  await expect(target).toBeFocused();
  await page.keyboard.press("Enter");
}
test("a scheduled conversation shows the instructions and links back to its task @phone", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Daily shipping · 01-10 07:00",
        metadata: { deerflow_origin: { kind: "schedule" } },
        messages: [
          launch("first"),
          { type: "ai", id: "answer", content: "Six deliveries." },
        ],
      },
    ],
    scheduledTasks: [task],
  });
  await page.goto(url);
  const card = page.getByRole("group", {
    name: "Scheduled task: Daily shipping",
  });
  await expect(card).toContainText(task.prompt);
  await expect(card).toContainText("It ran Wednesday, Jan 10, 2024 at 7:00 AM");
  await expect(page.getByText("Internal launch envelope")).toHaveCount(0);
  await expect(page.getByText("Six deliveries.").first()).toBeVisible();
  await activate(
    page,
    page
      .getByTestId("latest-reply-actions")
      .getByRole("button", { name: "More", exact: true }),
  );
  await expect(
    page.getByRole("button", { name: /^Edit my message/ }),
  ).toHaveCount(0);
  await page.keyboard.press("Escape");
  await activate(page, card.getByRole("link", { name: "Open the task" }));
  await expect(page).toHaveURL(/scheduled-tasks\?task=warehouse$/);
  await expect(page.getByRole("heading", { name: task.title })).toBeVisible();
  await page.goBack();
  await expect(card).toBeVisible();
  await activate(page, page.getByTestId("conversation-more"));
  await activate(page, page.getByRole("button", { name: "Open the task" }));
  await expect(page).toHaveURL(/scheduled-tasks\?task=warehouse$/);
});
test("a reused conversation keeps its own messages and counts paused tasks too @phone", async ({
  page,
}) => {
  const messages = [
    launch("first"),
    { type: "ai", id: "one", content: "One delivery." },
    { type: "human", id: "person", content: "What about returns?" },
    { type: "ai", id: "reply", content: "No returns." },
    launch("second"),
    { type: "ai", id: "two", content: "Two deliveries." },
    launch("third"),
    { type: "ai", id: "three", content: "Three deliveries." },
  ];
  mockLangGraphAPI(page, {
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Dispatch", messages }],
    scheduledTasks: [task, { ...task, id: "paused", status: "paused" }],
  });
  const requests: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/scheduled-tasks/warehouse/runs?"))
      requests.push(r.url());
  });
  await page.goto(url);
  await expect(
    page.getByRole("group", { name: "Scheduled task: Daily shipping" }),
  ).toHaveCount(3);
  await expect(page.getByText("What about returns?").first()).toBeVisible();
  await expect(page.getByText("Internal launch envelope")).toHaveCount(0);
  await activate(page, page.getByTestId("conversation-more"));
  await activate(
    page,
    page.getByRole("button", {
      name: "Scheduled tasks of this conversation 2 tasks",
    }),
  );
  await expect(page).toHaveURL(
    new RegExp("scheduled-tasks\\?conversation=" + MOCK_THREAD_ID + "$"),
  );
  await expect(page.getByText(/^Showing the tasks/)).toBeVisible();
  expect(requests).toHaveLength(1);
});
test("a deleted task still has its launch instructions @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Archived shipment",
        messages: [launch("first")],
      },
    ],
    scheduledTasks: [],
  });
  await page.route("**/api/scheduled-tasks/warehouse/runs?*", (r) =>
    r.fulfill({ status: 404, json: { detail: "unavailable" } }),
  );
  await page.goto(url);
  await expect(page.getByText(/It did not finish|unavailable/)).toHaveCount(0);
  await activate(page, page.getByRole("link", { name: "Open the task" }));
  await expect(
    page.getByText("This task no longer exists", { exact: true }),
  ).toBeVisible();
});
