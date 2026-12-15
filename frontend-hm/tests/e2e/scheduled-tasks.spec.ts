import { expect, test } from "@playwright/test";

import { openConversationMenu } from "./utils/conversation-menu";
import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

test.describe.configure({ mode: "serial" });

test("scheduled tasks page is reachable from sidebar", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [],
    scheduledTasks: [
      {
        id: "task-1",
        thread_id: "thread-1",
        title: "Daily summary",
        prompt: "Summarize thread",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T01:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto("/workspace/chats/new");
  await page.getByRole("link", { name: /scheduled tasks/i }).click();
  await page.waitForURL("**/workspace/scheduled-tasks");
  await expect(page).toHaveURL(/workspace\/scheduled-tasks/);
  await expect(
    page.getByRole("button", { name: /Daily summary/i }),
  ).toBeVisible();
  await page.getByRole("button", { name: /Daily summary/i }).click();
  await expect(page.getByTestId("scheduled-task-runs")).toContainText(
    "It has not run yet.",
  );
});

test("thread page links to filtered scheduled tasks", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Thread with schedules",
        updated_at: "2025-06-01T12:00:00Z",
      },
    ],
    scheduledTasks: [
      {
        id: "task-1",
        thread_id: MOCK_THREAD_ID,
        title: "Thread task",
        prompt: "Summarize thread",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T01:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await openConversationMenu(page);
  await page
    .getByRole("button", {
      name: "Scheduled tasks of this conversation 1 task",
    })
    .click();
  await expect(page).toHaveURL(new RegExp(`conversation=${MOCK_THREAD_ID}`));
  await page.goBack();
  await expect(page).toHaveURL(
    new RegExp(`/workspace/chats/${MOCK_THREAD_ID}$`),
  );
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("user can create a scheduled task from the page", async ({ page }) => {
  mockLangGraphAPI(page, { threads: [], scheduledTasks: [] });

  await page.goto("/workspace/scheduled-tasks");
  await page
    .getByRole("button", { name: "New task", exact: true })
    .first()
    .click();
  const createForm = page.getByTestId("scheduled-task-create-form");
  await createForm.getByText("Once", { exact: true }).click();
  await createForm.getByLabel("Day", { exact: true }).fill("2035-07-02");
  await createForm.getByLabel("Time", { exact: true }).fill("09:00");
  await createForm.getByLabel("Name", { exact: true }).fill("Created from UI");
  await createForm.getByLabel(/^What should /).fill("Summarize thread");
  await createForm
    .getByRole("button", { name: "Schedule", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: /Created from UI/i }),
  ).toBeVisible();
  await expect(
    page.getByTestId("scheduled-task-detail").getByText("Summarize thread"),
  ).toBeVisible();
});

test("duplicate fills the create form without creating a task", async ({
  page,
}) => {
  let createRequests = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith("/api/scheduled-tasks")
    ) {
      createRequests += 1;
    }
  });
  mockLangGraphAPI(page, {
    threads: [{ thread_id: "thread-copy-source", title: "Warehouse planning" }],
    scheduledTasks: [
      {
        id: "task-copy-source",
        thread_id: "thread-copy-source",
        context_mode: "reuse_thread",
        title: "Daily summary",
        prompt: "Summarize this conversation",
        schedule_type: "cron",
        schedule_spec: { cron: "0 18 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-08-28T18:00:00Z",
        last_run_at: null,
        last_run_id: null,
        last_thread_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-08-01T00:00:00Z",
        updated_at: "2026-08-01T00:00:00Z",
      },
    ],
  });

  await page.goto("/workspace/scheduled-tasks");
  await page.getByTestId("scheduled-task-item-task-copy-source").click();
  await page
    .getByTestId("scheduled-task-detail")
    .getByRole("button", { name: "More", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Make a copy/ })
    .click();

  const createForm = page.getByTestId("scheduled-task-create-form");
  await expect(createForm.getByLabel("Name", { exact: true })).toHaveValue(
    "Daily summary (copy)",
  );
  await expect(createForm.getByLabel(/^What should /)).toHaveValue(
    "Summarize this conversation",
  );
  await expect(createForm.getByText("Warehouse planning")).toBeVisible();
  await expect(createForm.getByTestId("schedule-preview")).toHaveText(
    /^Runs every day at 6:00 PM, UTC\. First: .+ at 6:00 PM\.$/,
  );
  await expect(
    createForm.getByRole("heading", { name: "New task" }),
  ).toBeFocused();
  expect(createRequests).toBe(0);
});

test("reuse-thread tasks explain their context and busy-thread queue behavior", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [{ thread_id: "thread-1", title: "Delivery notes", messages: [] }],
    scheduledTasks: [
      {
        id: "task-reuse",
        thread_id: "thread-1",
        context_mode: "reuse_thread",
        title: "Conversation summary",
        prompt: "Summarize this conversation",
        schedule_type: "cron",
        schedule_spec: { cron: "0 18 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T18:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto("/workspace/scheduled-tasks");

  await page.getByTestId("scheduled-task-item-task-reuse").click();
  const detail = page.getByTestId("scheduled-task-detail");
  await expect(
    detail.getByRole("link", { name: "Delivery notes" }),
  ).toHaveAttribute("href", "/workspace/chats/thread-1");
  await expect(detail).toContainText("It can read what it answered before.");
  await page.goto("/workspace/scheduled-tasks?new=1");

  const createForm = page.getByTestId("scheduled-task-create-form");
  await expect(createForm.getByRole("alert")).toHaveCount(0);
  await expect(
    createForm.getByText(/If that conversation is busy/),
  ).toHaveCount(0);
  await createForm
    .getByRole("radio", { name: "The same conversation every time" })
    .check();

  const createNotice = createForm.getByRole("group", {
    name: "Where it answers",
  });
  await expect(createNotice).toContainText(
    "It can read what it answered before, so it can say what changed.",
  );
  await expect(createNotice).toContainText(
    "If that conversation is busy at the time, the task waits until it is free.",
  );

  await createForm
    .getByRole("radio", { name: "A new conversation each time" })
    .check();
  await expect(createForm.getByRole("alert")).toHaveCount(0);
  await expect(
    createForm.getByText(/If that conversation is busy/),
  ).toHaveCount(0);
});

test("user can pause a scheduled task from the detail pane", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [],
    scheduledTasks: [
      {
        id: "task-1",
        thread_id: "thread-1",
        title: "Pausable task",
        prompt: "Summarize thread",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T01:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto("/workspace/scheduled-tasks");
  const detail = page.getByTestId("scheduled-task-detail");
  await page.getByTestId("scheduled-task-item-task-1").click();
  await detail.getByRole("button", { name: "More", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Pause/ })
    .click();
  await expect(
    detail.getByRole("button", { name: "Resume", exact: true }),
  ).toBeFocused();
  await expect(page.getByTestId("scheduled-task-item-task-1")).toBeVisible();
  await expect(
    page.getByTestId("scheduled-task-item-task-1").getByText(/paused/i),
  ).toBeVisible();
});

test("trigger shows a run entry in the detail pane", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [],
    scheduledTasks: [
      {
        id: "task-1",
        thread_id: "thread-1",
        title: "Triggerable task",
        prompt: "Summarize thread",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T01:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto("/workspace/scheduled-tasks");
  await page.getByTestId("scheduled-task-item-task-1").click();
  await page.getByRole("button", { name: "More", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Run now/ })
    .click();
  const history = page.getByTestId("scheduled-task-runs");
  await expect(history.getByRole("listitem")).toHaveCount(1);
  await expect(history).toContainText("Done · started by you");
});

test("active and paused tasks keep their own groups and selection follows the address", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [],
    scheduledTasks: [
      {
        id: "task-enabled",
        thread_id: "thread-1",
        title: "Enabled task",
        prompt: "Enabled prompt",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-07-02T01:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
      {
        id: "task-paused",
        thread_id: "thread-2",
        title: "Paused task",
        prompt: "Paused prompt",
        schedule_type: "cron",
        schedule_spec: { cron: "0 10 * * *" },
        timezone: "UTC",
        status: "paused",
        next_run_at: "2026-07-02T02:00:00+00:00",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: "2026-07-01T00:00:00+00:00",
        updated_at: "2026-07-01T00:00:00+00:00",
      },
    ],
  });

  await page.goto("/workspace/scheduled-tasks");
  await page.getByTestId("scheduled-task-item-task-paused").click();
  await expect(
    page.getByTestId("scheduled-task-detail").getByText("Paused task"),
  ).toBeVisible();

  await page.goBack();
  await expect(
    page.getByTestId("scheduled-task-item-task-paused"),
  ).toBeFocused();
  await page.getByTestId("scheduled-task-item-task-enabled").click();

  await expect(
    page.getByTestId("scheduled-task-detail").getByText("Enabled task"),
  ).toBeVisible();
  await expect(
    page.getByTestId("scheduled-task-item-task-enabled"),
  ).toBeVisible();
  await expect(
    page
      .getByRole("region", { name: "Paused", exact: true })
      .getByTestId("scheduled-task-item-task-paused"),
  ).toBeVisible();
});
