import { expect, test, type Locator, type Page } from "@playwright/test";

import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

const pagePath = "/workspace/scheduled-tasks";
const sample: ScheduledTask = {
  id: "stock-check",
  title: "Check the stock list",
  prompt: "Compare the count with the stock register.",
  thread_id: null,
  last_thread_id: null,
  context_mode: "fresh_thread_per_run",
  schedule_type: "cron",
  schedule_spec: { cron: "0 7 * * 1,2,3,4,5" },
  timezone: "America/Denver",
  status: "enabled",
  next_run_at: "2026-11-15T13:30:00Z",
  last_run_at: null,
  last_run_id: null,
  last_error: null,
  run_count: 0,
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};

async function nativeKey(page: Page, target: Locator) {
  await expect(target).toBeInViewport();
  await target.evaluate(async (element) => {
    await document.fonts.ready;
    let before = "",
      steady = 0;
    for (let i = 0; i < 120; i += 1) {
      await new Promise(requestAnimationFrame);
      const box = JSON.stringify(element.getBoundingClientRect());
      steady = box === before ? steady + 1 : 0;
      before = box;
      if (steady >= 15) {
        element.focus({ preventScroll: true });
        return;
      }
    }
    throw new Error("The control did not settle");
  });
  await expect(target).toBeFocused();
  await page.keyboard.press("Enter");
}

function taskRow(page: Page, task = sample) {
  return page.getByTestId(`scheduled-task-item-${task.id}`);
}

async function setup(page: Page, tasks = [sample]) {
  await page.clock.setFixedTime(new Date("2026-11-14T20:00:00Z"));
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Stock planning", messages: [] },
    ],
    scheduledTasks: tasks,
  });
}

test("a task opens at its own address, and Back returns focus to its row @phone", async ({
  page,
}) => {
  await setup(page);
  await page.goto(pagePath);
  await expect(page.getByRole("main")).toHaveCount(1);
  await expect(page.getByRole("heading", { name: "Active" })).toBeVisible();
  const row = taskRow(page);
  await expect(row).toContainText("Every weekday at 7:00 AM");
  await expect(row).toContainText("Next: tomorrow at 6:30 AM, Denver time");
  await nativeKey(page, row);
  await expect(page).toHaveURL(/\?task=stock-check$/);
  const detail = page.getByTestId("scheduled-task-detail");
  await expect(
    detail.getByRole("heading", { name: sample.title }),
  ).toBeFocused();
  await expect(detail.getByText("Times are in Denver time.")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(pagePath + "$"));
  await expect(row).toBeFocused();
  await page.goto(pagePath + "?task=stock-check");
  await expect(detail).toContainText(sample.prompt);
});

test("older history adds twenty and focuses the first added row @phone", async ({
  page,
}) => {
  await setup(page);
  const rows: ScheduledTaskRun[] = Array.from({ length: 45 }, (_, index) => ({
    id: "attempt-" + index,
    task_id: sample.id,
    thread_id: index === 0 ? null : MOCK_THREAD_ID,
    run_id: null,
    scheduled_for: "2026-11-13T13:30:00Z",
    trigger: index === 0 ? "scheduled" : "manual",
    status: index === 0 ? "skipped" : "success",
    summary: "Daily check " + index,
    error: null,
    attempt_count: 1,
    started_at: index === 0 ? null : "2026-11-13T13:30:00Z",
    finished_at: "2026-11-13T13:32:00Z",
    created_at: "2026-11-13T13:30:00Z",
  }));
  await page.route("**/api/scheduled-tasks/stock-check/runs?*", (route) => {
    const params = new URL(route.request().url()).searchParams;
    const start = Number(params.get("offset"));
    return route.fulfill({
      json: rows.slice(start, start + Number(params.get("limit"))),
    });
  });
  await page.goto(pagePath + "?task=stock-check");
  const list = page.getByTestId("scheduled-task-runs");
  await expect(list.getByRole("listitem")).toHaveCount(20);
  await expect(
    list.getByRole("listitem").first().getByRole("link"),
  ).toHaveCount(0);
  await expect(list.getByRole("listitem").nth(1)).toContainText(
    "· started by you",
  );
  const older = list.getByRole("button", { name: "Show older" });
  await older.scrollIntoViewIfNeeded();
  await nativeKey(page, older);
  await expect(list.getByRole("listitem")).toHaveCount(40);
  await expect(
    list.getByRole("link").filter({ hasText: "Daily check 20" }),
  ).toBeFocused();
  await older.scrollIntoViewIfNeeded();
  await nativeKey(page, older);
  await expect(list.getByRole("listitem")).toHaveCount(45);
  await expect(older).toBeHidden();
});

test("delete confirmation opens on Cancel and closes by browser Back @phone", async ({
  page,
}) => {
  await setup(page);
  await page.goto(pagePath + "?task=stock-check");
  const more = page
    .getByTestId("scheduled-task-detail")
    .getByRole("button", { name: "More", exact: true });
  await more.scrollIntoViewIfNeeded();
  await nativeKey(page, more);
  const actions = page.getByRole("dialog", { name: "More" });
  await nativeKey(page, actions.getByRole("button", { name: "Delete…" }));
  const confirm = page.getByRole("dialog", { name: "Delete this task?" });
  await expect(
    confirm.getByRole("button", { name: "Cancel", exact: true }),
  ).toBeFocused();
  await page.goBack();
  await expect(confirm).toBeHidden();
  await expect(page.getByTestId("scheduled-task-detail")).toContainText(
    sample.title,
  );
  await expect(more).toBeFocused();
  await nativeKey(page, more);
  await nativeKey(page, actions.getByRole("button", { name: "Delete…" }));
  await nativeKey(
    page,
    confirm.getByRole("button", { name: "Delete", exact: true }),
  );
  await expect(page).toHaveURL(new RegExp(pagePath + "$"));
  await expect(page.getByText("Deleted “" + sample.title + "”.")).toBeVisible();
  await expect(taskRow(page)).toBeHidden();
});

test("refresh keeps More open, and Run now focuses the conversation @phone", async ({
  page,
}) => {
  let loads = 0;
  const failedTask = {
    ...sample,
    last_run_at: "2026-11-13T13:30:00Z",
    latest_scheduled_run: {
      status: "failed" as const,
      error: "the task stopped before it finished",
      finished_at: "2026-11-13T13:32:00Z",
    },
  };
  await setup(page, [failedTask]);
  await page.clock.install({ time: new Date("2026-11-14T20:00:00Z") });
  await page.route("**/api/scheduled-tasks", (request) => {
    if (request.request().method() !== "GET") return request.fallback();
    loads += 1;
    return request.fulfill({ json: [failedTask] });
  });
  await page.route("**/api/scheduled-tasks/stock-check/trigger", (request) =>
    request.fulfill({
      json: {
        id: sample.id,
        triggered: true,
        outcome: "running",
        thread_id: MOCK_THREAD_ID,
      },
    }),
  );
  await page.goto(pagePath + "?task=stock-check");
  const detail = page.getByTestId("scheduled-task-detail");
  const more = detail.getByRole("button", { name: "More", exact: true });
  await more.scrollIntoViewIfNeeded();
  await nativeKey(page, more);
  const dialog = page.getByRole("dialog", { name: "More" });
  const run = dialog.getByRole("button", { name: /^Run now/ });
  await expect(run).toBeFocused();
  const previous = loads;
  await page.clock.fastForward(30_001);
  await expect.poll(() => loads).toBeGreaterThan(previous);
  await expect(dialog).toBeVisible();
  await expect(run).toBeFocused();
  await nativeKey(page, run);
  await expect(dialog).toBeHidden();
  await expect(
    detail.getByText(/You started it at .+, Denver time\./),
  ).toBeVisible();
  await expect(detail.getByText(/^It did not finish /)).toBeVisible();
  await expect(
    detail.getByRole("link", { name: "Open the conversation", exact: true }),
  ).toBeFocused();
});

test("a queued manual start reports where focus went and the later refresh leaves it alone @phone", async ({
  page,
}) => {
  let task: ScheduledTask = {
    ...sample,
    last_run_at: "2026-11-13T13:30:00Z",
    latest_scheduled_run: {
      status: "failed",
      error: "the task stopped before it finished",
      finished_at: "2026-11-13T13:32:00Z",
    },
  };
  await setup(page, [task]);
  await page.clock.install({ time: new Date("2026-11-14T20:00:00Z") });
  await page.route("**/api/scheduled-tasks", (request) =>
    request.request().method() === "GET"
      ? request.fulfill({ json: [task] })
      : request.fallback(),
  );
  await page.route("**/api/scheduled-tasks/stock-check/trigger", (request) =>
    request.fulfill({
      json: {
        id: sample.id,
        triggered: true,
        outcome: "queued",
        thread_id: MOCK_THREAD_ID,
      },
    }),
  );
  await page.goto(pagePath + "?task=stock-check");
  const detail = page.getByTestId("scheduled-task-detail");
  await nativeKey(
    page,
    detail.getByRole("button", { name: "Run now", exact: true }),
  );
  const waiting = detail.getByRole("status");
  await expect(waiting).toContainText("Waiting to start.");
  await expect(waiting).toBeFocused();
  const more = detail.getByRole("button", { name: "More", exact: true });
  await more.evaluate((element) => element.focus({ preventScroll: true }));
  await expect(more).toBeFocused();
  task = {
    ...task,
    active_run_status: "running",
    last_run_id: "started-manual-run",
    last_thread_id: MOCK_THREAD_ID,
    updated_at: "2026-11-14T20:00:05Z",
  };
  await page.clock.fastForward(30_001);
  await expect(
    detail.getByRole("link", { name: "Open the conversation", exact: true }),
  ).toBeVisible();
  await expect(more).toBeFocused();
});

test("finished tasks open twenty more and focus the first one added @phone", async ({
  page,
}) => {
  const finished = Array.from({ length: 30 }, (_, index) => ({
    ...sample,
    id: "finished-" + index,
    title: "Completed shipment " + (index + 1),
    status: "completed" as const,
    last_run_at: new Date(Date.UTC(2026, 9, 30 - index, 13)).toISOString(),
  }));
  await setup(page, finished);
  await page.goto(pagePath);
  const group = page.getByRole("region", { name: "Finished", exact: true });
  await expect(group.getByRole("listitem")).toHaveCount(5);
  const more = group.getByRole("button", { name: "Show 20 more" });
  await more.scrollIntoViewIfNeeded();
  await nativeKey(page, more);
  await expect(group.getByRole("listitem")).toHaveCount(25);
  await expect(taskRow(page, finished[5])).toBeFocused();
});
