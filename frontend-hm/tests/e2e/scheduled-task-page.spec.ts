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

const limited = "the task did not finish within 10 minutes; still running";
const lastAt = "2026-11-13T13:30:00Z";
const reused: ScheduledTask = {
  ...sample,
  thread_id: MOCK_THREAD_ID,
  context_mode: "reuse_thread",
};

test("task outcomes include the latest scheduled failure in a conversation @phone", async ({
  page,
}) => {
  const task = {
    ...reused,
    last_run_at: lastAt,
    latest_scheduled_run: {
      status: "failed" as const,
      error: limited,
      finished_at: "2026-11-13T13:40:00Z",
    },
  };
  await setup(page, [task]);
  await page.route("**/api/threads/*/scheduled-tasks", (route) =>
    route.fulfill({ json: [task] }),
  );
  await page.goto(pagePath + "?conversation=" + MOCK_THREAD_ID);
  await expect(taskRow(page)).toContainText("Did not finish last time");
  await taskRow(page).click();
  const block = page
    .getByTestId("scheduled-task-detail")
    .getByRole("status")
    .first();
  await expect(block).toContainText(/Last time: .*it did not finish/);
  await expect(block).toContainText("still working after 10 minutes");
  await expect(page.getByTestId("scheduled-task-runs")).not.toContainText(
    "It has not run yet.",
  );
});

for (const narrowed of [false, true]) {
  test(`task outcomes use the manual result after refresh and reload in the ${narrowed ? "conversation" : "full"} list @phone`, async ({
    page,
  }) => {
    const scheduled = {
      ...sample,
      last_run_at: lastAt,
      latest_scheduled_run: {
        status: "success" as const,
        error: null,
        finished_at: lastAt,
      },
    };
    await setup(page, [scheduled]);
    const started = "2026-11-14T18:30:00Z";
    const finished = "2026-11-14T18:40:00Z";
    const row: ScheduledTaskRun = {
      id: "trial",
      task_id: sample.id,
      trigger: "manual",
      status: "failed",
      scheduled_for: started,
      started_at: started,
      finished_at: finished,
      created_at: started,
      error: limited,
      attempt_count: 1,
      summary: null,
      thread_id: MOCK_THREAD_ID,
      run_id: null,
    };
    let triggered = false;
    let ended = false;
    let sawRunning = false;
    await page.route(
      /\/api\/(?:threads\/[^/]+\/)?scheduled-tasks$/,
      (route) => {
        if (
          triggered &&
          !ended &&
          (!narrowed || route.request().url().includes("/threads/"))
        )
          sawRunning = true;
        return route.fulfill({
          json: [
            ended
              ? {
                  ...scheduled,
                  last_run_at: started,
                  updated_at: finished,
                  last_error: limited,
                }
              : triggered
                ? {
                    ...scheduled,
                    active_run_status: "running",
                    updated_at: started,
                  }
                : scheduled,
          ],
        });
      },
    );
    await page.route("**/api/scheduled-tasks/*/trigger", (route) => {
      triggered = true;
      return route.fulfill({
        json: {
          id: sample.id,
          triggered: true,
          outcome: "launched",
          existing: false,
          thread_id: MOCK_THREAD_ID,
        },
      });
    });
    await page.route("**/api/scheduled-tasks/*/runs?*", (route) =>
      route.fulfill({ json: ended ? [row] : [] }),
    );
    await page.goto(
      pagePath +
        "?task=" +
        sample.id +
        (narrowed ? "&conversation=" + MOCK_THREAD_ID : ""),
    );
    const detail = page.getByTestId("scheduled-task-detail");
    await expect(detail).toContainText(/Last time: .+, done/);
    await detail.getByRole("button", { name: "More", exact: true }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /^Run now/ })
      .click();
    await expect(detail).toContainText("Running now");
    expect(triggered).toBe(true);
    await expect.poll(() => sawRunning).toBe(true);
    ended = true;
    for (const reload of [false, true]) {
      if (reload) await page.reload();
      await expect(detail.getByTestId("scheduled-task-runs")).toContainText(
        "Did not finish",
        { timeout: 22000 },
      );
      const block = detail.getByRole("status").first();
      await expect(block).toContainText(
        /Last time: today at 11:30 AM.*it did not finish/,
      );
      await expect(block).toContainText("still working after 10 minutes");
    }
  });
}

test("task outcomes distinguish list failure from a missing task at its edit address @phone", async ({
  page,
}) => {
  await setup(page);
  let failed = true;
  await page.route("**/api/scheduled-tasks", (route) =>
    failed ? route.fulfill({ status: 503, json: {} }) : route.fallback(),
  );
  await page.goto(pagePath + "?task=" + sample.id);
  await expect(
    page
      .getByText(/Your scheduled tasks could not be loaded/)
      .filter({ visible: true }),
  ).toBeVisible({ timeout: 18000 });
  await expect(page.getByText("This task no longer exists")).toHaveCount(0);
  failed = false;
  await nativeKey(page, page.getByRole("button", { name: "Try again" }));
  await expect(page.getByRole("heading", { name: sample.title })).toBeFocused();
  await expect(page.getByTestId("scheduled-task-detail")).toContainText(
    sample.title,
  );
  await page.goto(pagePath + "?task=missing&edit=1");
  await expect(
    page.getByRole("heading", { name: "This task no longer exists" }),
  ).toBeVisible();
  await expect(page.getByText(/It may have been deleted/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Show all/ })).toBeVisible();
});

test("task outcomes distinguish loading, unavailable and recovered history @phone", async ({
  page,
}) => {
  await setup(page, [{ ...sample, last_run_at: lastAt }]);
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  let failed = true;
  await page.route("**/api/scheduled-tasks/*/runs?*", async (route) => {
    await hold;
    return failed
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({
          json: [
            {
              id: "first",
              scheduled_for: lastAt,
              trigger: "scheduled",
              status: "success",
              started_at: lastAt,
              finished_at: lastAt,
            },
          ],
        });
  });
  await page.goto(pagePath + "?task=" + sample.id);
  const history = page.getByTestId("scheduled-task-runs");
  await expect(history).toContainText(/Loading/);
  await expect(history).not.toContainText("It has not run yet.");
  release();
  await expect(history).toContainText("Its runs could not be loaded.", {
    timeout: 18000,
  });
  await expect(history).not.toContainText("It has not run yet.");
  failed = false;
  await history.getByRole("button", { name: "Try again" }).click();
  await expect(history.getByRole("listitem")).toHaveCount(1);
});

for (const status of [503, 403, 404]) {
  test(
    "task outcomes while waiting for a conversation and after " +
      status +
      " @phone",
    async ({ page }) => {
      await setup(page, [reused]);
      let release!: () => void;
      const hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      await page.route(
        "**/api/langgraph/threads/" + MOCK_THREAD_ID,
        async (route) => {
          await hold;
          await route.fulfill({ status, json: {} });
        },
      );
      await page.goto(pagePath + "?task=" + sample.id);
      const detail = page.getByTestId("scheduled-task-detail");
      await expect(
        detail.getByRole("heading", { name: "Where it answers" }),
      ).toBeVisible();
      await expect(detail).not.toContainText("is gone");
      release();
      if (status === 404)
        await expect(detail).toContainText(
          "The conversation it answered in is gone.",
        );
      else {
        await expect(detail).toContainText(
          "The conversation's name could not be loaded.",
        );
        await expect(detail).not.toContainText("is gone");
        await expect(
          detail.getByRole("link", { name: "Open the conversation" }),
        ).toHaveAttribute("href", new RegExp(MOCK_THREAD_ID));
      }
    },
  );
}

test("task outcomes name the destination after cancelling a copy or filtering by origin @phone", async ({
  page,
}) => {
  const other = {
    ...reused,
    id: "returns",
    title: "Check the returns",
    thread_id: "returns-chat",
  };
  await setup(page, [reused, other]);
  await page.route("**/api/langgraph/threads/returns-chat", (route) =>
    route.fulfill({
      json: { thread_id: other.thread_id, values: { title: "Return dates" } },
    }),
  );
  await page.route("**/api/threads/*/scheduled-tasks", (route) =>
    route.fulfill({ json: [other] }),
  );
  await page.goto(pagePath);
  await taskRow(page).click();
  const detail = page.getByTestId("scheduled-task-detail");
  await expect(
    detail.getByRole("link", { name: "Stock planning" }),
  ).toBeVisible();
  await detail.getByRole("button", { name: "More", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /Make a copy/ })
    .click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(detail).toContainText(sample.title);
  await page.goBack();
  await taskRow(page, other).click();
  const destination = detail.getByRole("link", { name: "Return dates" });
  await expect(destination).toHaveAttribute("href", /returns-chat/);
  await page.goto(pagePath + "?conversation=" + MOCK_THREAD_ID);
  await taskRow(page, other).click();
  await expect(destination).toHaveAttribute("href", /returns-chat/);
});

test("task outcomes retry the unavailable older page and focus its first row @phone", async ({
  page,
}) => {
  await setup(page);
  let failed = true;
  await page.route("**/api/scheduled-tasks/*/runs?*", (route) => {
    const offset = Number(
      new URL(route.request().url()).searchParams.get("offset"),
    );
    if (offset && failed) return route.fulfill({ status: 503, json: {} });
    return route.fulfill({
      json: Array.from({ length: 21 - offset }, (_, i) => ({
        id: "attempt-" + (i + offset),
        trigger: "scheduled",
        status: "success",
        scheduled_for: lastAt,
        started_at: lastAt,
        finished_at: lastAt,
        summary: "Item " + (i + offset),
        thread_id: MOCK_THREAD_ID,
      })),
    });
  });
  await page.goto(pagePath + "?task=" + sample.id);
  const history = page.getByTestId("scheduled-task-runs");
  await history.getByRole("button", { name: "Show older" }).click();
  await expect(history).toContainText("Its runs could not be loaded.", {
    timeout: 18000,
  });
  await expect(history.getByRole("listitem")).toHaveCount(20);
  failed = false;
  await history.getByRole("button", { name: "Try again" }).click();
  await expect(history.getByRole("listitem")).toHaveCount(21);
  await expect(
    history.getByRole("link").filter({ hasText: "Item 20" }),
  ).toBeFocused();
});

test("an interrupted scheduled goal opens its earlier results without suggesting a rerun @phone", async ({
  page,
}) => {
  await setup(page, [
    {
      ...sample,
      schedule_type: "once",
      status: "failed",
      last_error: "model_stream_interrupted",
      last_thread_id: MOCK_THREAD_ID,
      last_run_at: "2026-11-13T13:30:00Z",
    },
  ]);
  await page.route("**/api/scheduled-tasks/stock-check/runs?*", (route) =>
    route.fulfill({
      json: [
        {
          id: "receipt-check",
          task_id: sample.id,
          thread_id: MOCK_THREAD_ID,
          run_id: "run-1",
          scheduled_for: "2026-11-13T13:30:00Z",
          started_at: "2026-11-13T13:30:00Z",
          trigger: "scheduled",
          status: "unmet",
          error: "model_stream_interrupted",
        },
      ],
    }),
  );
  await page.goto(pagePath + "?task=stock-check");
  const detail = page.getByTestId("scheduled-task-detail");
  const status = detail.getByRole("status").filter({
    hasText: "The actions in that reply did not run.",
  });
  await expect(status).toContainText("Check the earlier results");
  await expect(detail.getByRole("button", { name: "Run now" })).toHaveCount(0);
  const run = detail
    .getByRole("listitem")
    .filter({ hasText: "Interrupted, goal not reached" });
  await expect(run).toContainText("The actions in that reply did not run.");
  await expect(
    detail.getByRole("link", { name: "Open the conversation", exact: true }),
  ).toHaveAttribute("href", `/workspace/chats/${MOCK_THREAD_ID}`);
});

for (const pause of [
  {
    reason: "stopped by the agent in run receipt-run",
    explanation: "Stopped itself",
    action: "Resume",
  },
  {
    reason: "schedule can no longer be computed: time zone",
    explanation: "it can no longer work out when to run it",
    action: "Edit",
  },
]) {
  test(`an interrupted run keeps the schedule pause and offers review before ${pause.action} @phone`, async ({
    page,
  }) => {
    const finished = "2026-11-13T13:32:00Z";
    await setup(page, [
      {
        ...sample,
        status: "paused",
        next_run_at: null,
        last_run_id: "receipt-run",
        last_run_at: lastAt,
        last_thread_id: MOCK_THREAD_ID,
        last_error: pause.reason,
        stop_condition: "All receipts match",
        latest_scheduled_run: {
          status: "failed",
          error:
            "the model's reply was interrupted before its tool calls could run, so the task stopped before it finished",
          finished_at: finished,
        },
      },
    ]);
    await page.goto(pagePath + "?task=stock-check");
    const status = page
      .getByTestId("scheduled-task-detail")
      .getByRole("status")
      .filter({ hasText: "The actions in that reply did not run." });
    await expect(status).toContainText(pause.explanation);
    if (pause.action === "Resume")
      await expect(status).toContainText("All receipts match");
    const actions = status.locator("..").locator("a[href],button");
    await expect(actions).toHaveText(["Open the conversation", pause.action]);
    await expect(actions.first()).toHaveAttribute(
      "href",
      `/workspace/chats/${MOCK_THREAD_ID}`,
    );
    await actions.first().focus();
    await expect(actions.first()).toBeInViewport();
    await page.keyboard.press("Tab");
    await expect(actions.last()).toBeFocused();
    await expect(actions.last()).toBeInViewport();
    expect(
      await status.evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
  });
}

test("a title edit after the deadline preserves the finished schedule status when both limits were set @phone", async ({
  page,
}) => {
  const task: ScheduledTask = {
    ...sample,
    title: "Stock check",
    status: "completed",
    next_run_at: null,
    run_count: 2,
    last_run_at: lastAt,
    last_thread_id: MOCK_THREAD_ID,
    last_error: "model_stream_interrupted",
    updated_at: lastAt,
    end_at: "2026-11-14T13:30:00Z",
    max_runs: 2,
    automatic_runs_used: 2,
  };
  await setup(page, [task]);
  await page.goto(pagePath + "?task=stock-check");
  const detail = page.getByTestId("scheduled-task-detail");
  const status = detail
    .getByRole("status")
    .filter({ hasText: "The actions in that reply did not run." });
  for (const title of ["Stock check", "Renamed stock check"]) {
    if (title !== task.title) {
      await page.route("**/api/scheduled-tasks", (route) =>
        route.fulfill({
          json: [{ ...task, title, updated_at: "2026-11-15T13:30:00Z" }],
        }),
      );
      await page.reload();
    }
    await expect(
      detail.getByRole("heading", { name: title, exact: true }),
    ).toBeVisible();
    await expect(status).toContainText("The schedule has ended.");
    await expect(status).not.toContainText("last day");
    await expect(status).not.toContainText("times it was given");
  }
});
