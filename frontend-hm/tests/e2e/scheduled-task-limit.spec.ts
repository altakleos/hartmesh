import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  type MockAPIOptions,
} from "./utils/mock-api";

type Task = NonNullable<MockAPIOptions["scheduledTasks"]>[number];

function task(
  id: string,
  title: string,
  status: Task["status"],
  thread_id: string | null = null,
): Task {
  return {
    id,
    title,
    status,
    thread_id,
    prompt: "Check the delivery schedule.",
    schedule_type: "cron",
    schedule_spec: { cron: "0 9 * * *" },
    timezone: "UTC",
    next_run_at: null,
    last_run_at: null,
    last_run_id: null,
    last_error: null,
    run_count: 0,
    created_at: "2026-07-01T00:00:00Z",
    updated_at: "2026-07-01T00:00:00Z",
  };
}

async function setup(page: Page, tasks: Task[]) {
  mockLangGraphAPI(page, { threads: [], scheduledTasks: tasks });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: { scheduled_tasks: { max_active_tasks_per_user: 3 } },
    }),
  );
}

async function expectWithinPageWidth(page: Page, element: Locator) {
  const box = (await element.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
}

test("the active count is shared across filters and changes with each action @phone", async ({
  page,
}) => {
  const failing = {
    ...task("review", "Review pickup times", "enabled"),
    latest_scheduled_run: {
      status: "failed",
      error: "The delivery was late.",
      finished_at: "2026-07-01T10:00:00Z",
    },
  };
  await setup(page, [
    task("route", "Route deliveries", "enabled", MOCK_THREAD_ID),
    task("pack", "Pack orders", "running"),
    failing,
    task("notes", "Summarize notes", "paused"),
    task("finished", "Check the old list", "completed"),
    task("failed", "Make a printout", "failed"),
    task("cancelled", "Update an old order", "cancelled"),
  ]);
  await page.goto("/workspace/scheduled-tasks");
  const current = page.getByTestId("scheduled-task-detail");
  const form = page.getByTestId("scheduled-task-create-form");
  const create = form.getByRole("button", { name: "Create", exact: true });
  const count = (number: number) =>
    page.getByText(`${number} of 3 active scheduled tasks`, { exact: true });
  await expect(count(3)).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Review pickup times.*Failing/ }),
  ).toBeVisible();
  await expectWithinPageWidth(page, count(3));
  await expect(create).toBeDisabled();
  const createLimit = form.getByText(/^Pause or delete an active task/);
  await expect(createLimit).toBeVisible();
  await expectWithinPageWidth(page, createLimit);
  await page.getByRole("button", { name: /Summarize notes/ }).click();
  await expect(current.getByRole("button", { name: "Resume" })).toBeDisabled();
  const resumeLimit = current.getByText(/^Pause or delete an active task/);
  await expect(resumeLimit).toBeVisible();
  await expectWithinPageWidth(page, resumeLimit);
  await current.getByRole("button", { name: "Duplicate" }).click();
  await expect(form.getByPlaceholder("Task title")).toHaveValue(
    "Summarize notes (Copy)",
  );
  await expect(create).toBeDisabled();
  await expect(count(3)).toBeVisible();

  await page.getByRole("button", { name: /Route deliveries/ }).click();
  await current.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(count(2)).toBeVisible();
  await expect(create).toBeEnabled();
  await create.click();
  await expect(count(3)).toBeVisible();
  await page.getByRole("button", { name: /Summarize notes \(Copy\)/ }).click();
  await current.getByRole("button", { name: "Delete", exact: true }).click();
  await page
    .getByRole("dialog", { name: "Delete" })
    .getByRole("button", { name: "Delete", exact: true })
    .click();
  await expect(count(2)).toBeVisible();
  await page.getByRole("button", { name: /Route deliveries/ }).click();
  await current.getByRole("button", { name: "Resume" }).click();
  await expect(count(3)).toBeVisible();

  await page.goto(`/workspace/scheduled-tasks?thread_id=${MOCK_THREAD_ID}`);
  await expect(count(3)).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Route deliveries/ }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: /Pack orders/ })).toHaveCount(
    0,
  );
});

test("the page tells a person when existing tasks exceed the new limit @phone", async ({
  page,
}) => {
  await setup(
    page,
    Array.from({ length: 5 }, (_, index) =>
      task(`route-${index}`, `Delivery route ${index + 1}`, "enabled"),
    ),
  );
  await page.goto("/workspace/scheduled-tasks");
  await expect(page.getByText("5 of 3 active scheduled tasks")).toBeVisible();
  await expect(
    page.getByText(
      /You have 5 active scheduled tasks and the limit is 3\. They keep running\./,
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Delivery route \d/ }),
  ).toHaveCount(5);
  await expect(
    page.getByRole("button", { name: "Create", exact: true }),
  ).toBeDisabled();
});

const detail = "The planned delivery was revised.";
const refusals = [
  {
    code: "task_quota_exceeded",
    en: "The limit is 3 active scheduled tasks.",
    zh: "启用和运行中的定时任务上限为 3 项。",
  },
  {
    code: "once_in_past",
    en: "Choose a time in the future for this one-time task.",
    zh: "请为这项一次性任务选择将来的时间。",
  },
  {
    code: "once_too_soon",
    en: "The time is too soon for this task to start.",
    zh: "离任务开始的时间太近。",
  },
  {
    code: "once_time_passed",
    en: "The time for this one-time task has passed.",
    zh: "这项一次性任务的原定时间已过。",
  },
  {
    code: "task_changed",
    en: "The scheduled task action could not be completed.",
    zh: "未能完成定时任务操作。",
  },
];

for (const language of ["en", "zh"] as const) {
  for (const refusal of refusals) {
    test(`a stale view explains ${refusal.code} in ${language} @phone`, async ({
      page,
      baseURL,
    }) => {
      await page.context().addCookies([
        {
          name: "locale",
          value: language === "en" ? "en-US" : "zh-CN",
          url: baseURL!,
        },
      ]);
      await setup(page, []);
      await page.route("**/api/scheduled-tasks", (route) =>
        route.request().method() === "POST"
          ? route.fulfill({
              status: 409,
              json: {
                detail: {
                  code: refusal.code,
                  message: detail,
                  params: { limit: 3 },
                },
              },
            })
          : route.fallback(),
      );
      await page.goto("/workspace/scheduled-tasks");
      await expect(
        page.getByText(
          language === "en"
            ? "0 of 3 active scheduled tasks"
            : "启用和运行中的定时任务：0 项，上限 3 项",
        ),
      ).toBeVisible();
      const form = page.getByTestId("scheduled-task-create-form");
      await form
        .getByPlaceholder(language === "en" ? "Task title" : "任务标题")
        .fill("Check deliveries");
      await form
        .getByPlaceholder(language === "en" ? "Prompt" : "提示词")
        .fill("Check this week's delivery times.");
      await form
        .getByRole("button", {
          name: language === "en" ? "Create" : "创建",
          exact: true,
        })
        .click();
      const notice = page
        .locator("[data-sonner-toast][data-visible=true]")
        .filter({ hasText: refusal[language] });
      await expect(notice).toBeVisible();
      if (refusal.code === "task_changed")
        await expect(notice).toContainText(detail);
      else await expect(notice).not.toContainText(detail);
      await expect(notice).not.toContainText(/409|Conflict/);
      await expectWithinPageWidth(page, notice);
    });
  }
}
