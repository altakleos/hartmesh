import { expect, test, type Page } from "@playwright/test";

import type { ScheduledTaskNotice } from "@/core/scheduled-tasks/types";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

test.use({ timezoneId: "UTC" });

const failureTime = "2026-11-20T02:00:00Z";
const rawError =
  "the task did not finish within 15 minutes; execution retirement was unconfirmed at timeout";
const dailyTask = {
  id: "task-daily",
  thread_id: MOCK_THREAD_ID,
  title: "Daily summary",
  prompt: "Summarize recent notes.",
  schedule_type: "cron" as const,
  schedule_spec: { cron: "0 2 * * *" },
  timezone: "UTC",
  status: "enabled" as const,
  next_run_at: "2026-11-21T02:00:00Z",
  last_run_at: failureTime,
  last_run_id: "run-daily",
  last_error: rawError,
  run_count: 1,
  created_at: "2026-11-01T12:00:00Z",
  updated_at: failureTime,
  latest_scheduled_run: {
    status: "failed",
    error: rawError,
    finished_at: failureTime,
  },
};
const otherTask = {
  ...dailyTask,
  id: "task-other",
  title: "Weekly checklist",
  last_error: null,
  latest_scheduled_run: null,
};
const failureNotice: ScheduledTaskNotice = {
  id: "bbbbb11111aaaaa22222ccccc33333de",
  task_id: dailyTask.id,
  title: dailyTask.title,
  timezone: dailyTask.timezone,
  failures: 3,
  last_failure_at: failureTime,
};

async function installRoutes(
  page: Page,
  notices: () => ScheduledTaskNotice[],
  acknowledge?: (id: string) => void,
) {
  mockLangGraphAPI(page, { scheduledTasks: [otherTask, dailyTask] });
  await page.route("**/api/scheduled-tasks/notices", (route) =>
    route.fulfill({ json: notices() }),
  );
  await page.route("**/api/scheduled-tasks/*/notice/read", (route) => {
    expect(route.request().method()).toBe("POST");
    acknowledge?.(route.request().postDataJSON().notice_id);
    return route.fulfill({ status: 204 });
  });
  await page.route("**/api/scheduled-tasks/task-daily/runs", (route) =>
    route.fulfill({
      json: [
        {
          id: "failed-run",
          thread_id: MOCK_THREAD_ID,
          run_id: "run-daily",
          scheduled_for: failureTime,
          trigger: "scheduled",
          status: "failed",
          error: rawError,
        },
        {
          id: "queue-timeout",
          thread_id: "unused-thread",
          run_id: null,
          scheduled_for: failureTime,
          trigger: "scheduled",
          status: "failed",
          error: "scheduled task queue wait timeout exceeded",
        },
      ],
    }),
  );
}

const threeNotices = [
  failureNotice,
  {
    ...failureNotice,
    id: "a".repeat(32),
    task_id: otherTask.id,
    title: otherTask.title,
  },
  {
    ...failureNotice,
    id: "c".repeat(32),
    task_id: "task-monthly",
    title: "Monthly schedule",
  },
];

for (const viewport of [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
]) {
  for (const [name, notices] of [
    ["three notices", threeNotices],
    [
      "a long task name",
      [
        {
          ...failureNotice,
          title: "Monthly inventory and stock count ".repeat(4).slice(0, 130),
        },
      ],
    ],
  ] as const) {
    test(
      `keeps New chat ready to send with ${name} at ${viewport.width}px`,
      { tag: "@phone" },
      async ({ page, hasTouch }) => {
        test.skip(!hasTouch, "Exercises a phone with touch targets");
        await page.setViewportSize(viewport);
        await installRoutes(page, () => [...notices]);
        await page.route("**/api/v1/auth/preferences", (route) =>
          route.fulfill({ json: { first_reply_completed: false } }),
        );
        await page.goto("/workspace/chats/new");
        const banner = page.getByTestId("scheduled-task-notices");
        await expect(
          banner.getByRole("link", { name: "View task" }),
        ).toHaveCount(notices.length);
        await expect(page.getByTestId("new-chat-starters")).toBeAttached();
        const composer = page.getByRole("textbox", { name: "Message" });
        const send = page.getByRole("button", { name: "Send", exact: true });
        await expect(composer).toBeInViewport({ ratio: 1 });
        await expect(send).toBeInViewport({ ratio: 1 });
        await composer.fill("Check the schedule");
        await expect(send).toBeEnabled();
        await expect(send).toBeInViewport({ ratio: 1 });
        await send.tap();
        await expect(
          page.getByText("Hello from DeerFlow!", { exact: true }),
        ).toBeVisible();
      },
    );
  }
}

test(
  "moves focus through dismissed notices and then to the message field",
  { tag: "@phone" },
  async ({ page }) => {
    let pending = threeNotices.slice(0, 2);
    await installRoutes(
      page,
      () => pending,
      (id) => {
        pending = pending.filter((notice) => notice.id !== id);
      },
    );
    await page.goto("/workspace/chats/new");
    const banner = page.getByTestId("scheduled-task-notices");
    await banner
      .getByRole("button", { name: "Dismiss notice for “Daily summary”" })
      .press("Enter");
    const next = banner.getByRole("link", { name: "View task" });
    await expect(next).toHaveCount(1);
    await expect(next).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(
      banner.getByRole("button", {
        name: "Dismiss notice for “Weekly checklist”",
      }),
    ).toBeFocused();
    await page.keyboard.press("Space");
    await expect(banner).toBeEmpty();
    await expect(page.getByRole("textbox", { name: "Message" })).toBeFocused();
  },
);

test(
  "focuses the task name on arrival from a notice",
  { tag: "@phone" },
  async ({ page }) => {
    let pending = [failureNotice];
    await installRoutes(
      page,
      () => pending,
      () => {
        pending = [];
      },
    );
    await page.goto("/workspace/chats/new");
    await page.getByRole("link", { name: "View task" }).press("Enter");
    await expect(
      page
        .getByTestId("scheduled-task-detail")
        .getByText(dailyTask.title, { exact: true }),
    ).toBeFocused();
  },
);

test(
  "gives the conversation link in the run history a full-size target",
  { tag: "@workspace-smoke" },
  async ({ page, hasTouch }) => {
    await installRoutes(page, () => []);
    await page.goto("/workspace/scheduled-tasks?task_id=task-daily");
    const link = page
      .getByTestId("scheduled-task-run-list")
      .getByRole("link", { name: "Open conversation" });
    await expect(link).toBeVisible();
    expect((await link.boundingBox())?.height).toBeGreaterThanOrEqual(
      hasTouch ? 44 : 36,
    );
  },
);

test(
  "shows and clears a scheduled failure on the next workspace page",
  { tag: "@phone" },
  async ({ page }) => {
    if ((page.viewportSize()?.width ?? 0) > 360)
      await page.setViewportSize({ width: 1280, height: 800 });
    let pending = [failureNotice];
    const acknowledged: string[] = [];
    await installRoutes(
      page,
      () => pending,
      (id) => {
        acknowledged.push(id);
        pending = pending.filter((notice) => notice.id !== id);
      },
    );

    await page.goto("/workspace/chats/new");
    const banner = page.getByTestId("scheduled-task-notices");
    await expect(banner).toHaveRole("status");
    await expect(banner).toContainText(
      /“Daily summary” failed 3 times\..*02:00/,
    );
    const composer = page.getByRole("textbox", { name: "Message" });
    const send = page.getByRole("button", { name: "Send", exact: true });
    await composer.fill("Check the schedule");
    for (const control of [composer, send]) {
      await expect(control).toBeInViewport({ ratio: 1 });
      const bounds = (await control.boundingBox())!;
      expect(bounds.x).toBeGreaterThanOrEqual(0);
      expect(bounds.x + bounds.width).toBeLessThanOrEqual(
        page.viewportSize()!.width,
      );
    }

    const nav = page.getByRole("link", {
      name: "Scheduled tasks 1 unread task notice",
    });
    const closedSidebar = !(await nav.isVisible());
    if (closedSidebar)
      await page.locator('[data-sidebar="trigger"]:visible').first().click();
    await expect(nav).toBeVisible();
    if (closedSidebar) await page.keyboard.press("Escape");

    const viewTask = banner.getByRole("link", { name: "View task" });
    const dismiss = banner.getByRole("button", {
      name: "Dismiss notice for “Daily summary”",
    });
    await viewTask.focus();
    await page.keyboard.press("Tab");
    await expect(dismiss).toBeFocused();
    await viewTask.focus();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(/task_id=task-daily/);
    const detail = page.getByTestId("scheduled-task-detail");
    await expect(
      detail.getByText("Daily summary", { exact: true }),
    ).toBeVisible();
    await expect(banner).toBeEmpty();
    expect(acknowledged).toEqual([failureNotice.id]);
    await expect(
      page.getByTestId("scheduled-task-item-task-daily"),
    ).toContainText("Failing");
    await expect(
      detail
        .getByText("The task exceeded its time limit. Try a shorter task.")
        .first(),
    ).toBeVisible();
    const runs = page.getByTestId("scheduled-task-run-list");
    await expect(
      runs.getByRole("link", { name: "Open conversation" }),
    ).toHaveAttribute("href", `/workspace/chats/${MOCK_THREAD_ID}`);
    await expect(
      runs.getByText("The task waited too long to start. Try again later."),
    ).toBeVisible();
    await expect(
      runs.getByText("No conversation was started for this run."),
    ).toBeVisible();
  },
);

test(
  "refreshes an open page and only acknowledges a task explicitly opened or dismissed",
  { tag: "@phone" },
  async ({ page }) => {
    await page.clock.install();
    let pending: ScheduledTaskNotice[] = [];
    let polls = 0;
    const acknowledged: string[] = [];
    await installRoutes(
      page,
      () => {
        polls += 1;
        return pending;
      },
      (id) => {
        acknowledged.push(id);
        pending = pending.filter((notice) => notice.id !== id);
      },
    );

    await page.goto("/workspace/scheduled-tasks?task_id=task-other");
    const detail = page.getByTestId("scheduled-task-detail");
    await expect(
      detail.getByText("Weekly checklist", { exact: true }),
    ).toBeVisible();
    await expect.poll(() => polls).toBeGreaterThan(0);
    pending = [{ ...failureNotice, failures: 1 }];
    await page.clock.fastForward(15_001);
    const banner = page.getByTestId("scheduled-task-notices");
    await expect(banner).toContainText("“Daily summary” failed at");
    expect(acknowledged).toEqual([]);
    await banner
      .getByRole("button", { name: "Dismiss notice for “Daily summary”" })
      .click();
    await expect(banner).toBeEmpty();
    await expect(page.locator("#workspace-content")).toBeFocused();
    expect(acknowledged).toEqual([failureNotice.id]);
    await expect(
      page.getByTestId("scheduled-task-item-task-daily"),
    ).toContainText("Failing");

    const pauseNotice: ScheduledTaskNotice = {
      ...failureNotice,
      id: "aaaaa22222bbbbb33333ccccc44444de",
      failures: 0,
      last_failure_at: null,
      pause: { reason: "schedule_invalid", at: failureTime },
    };
    pending = [pauseNotice];
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({
        json: [
          otherTask,
          {
            ...dailyTask,
            status: "paused",
            last_error: "schedule can no longer be computed: unknown time zone",
          },
        ],
      }),
    );
    await page.clock.fastForward(15_001);
    await expect(banner).toContainText("“Daily summary” was paused at");
    await expect(banner).toContainText(
      "The next run time could not be calculated. Fix the schedule before resuming.",
    );
    const task = page.getByTestId("scheduled-task-item-task-daily");
    await expect(task).toContainText("Paused");
    await expect(task).toContainText(
      "The next run time could not be calculated. Fix the schedule before resuming.",
    );
    await task.click();
    await expect(
      detail.getByText("Daily summary", { exact: true }),
    ).toBeVisible();
    await expect(banner).toBeEmpty();
    expect(acknowledged).toEqual([failureNotice.id, pauseNotice.id]);
  },
);
