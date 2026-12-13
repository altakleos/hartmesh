import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test } from "@rstest/core";

import { GatewayApiError } from "@/core/api/errors";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { scheduledTaskRefusal } from "@/core/scheduled-tasks/presentation";

const { ui_codes } = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/scheduled_task_errors_contract.json"),
    "utf-8",
  ),
) as { ui_codes: string[] };

const detail = "The server supplied this detail.";
const params = {
  min_seconds: 300,
  max_seconds: 7200,
  max_chars: 600,
  used: 7,
  max_runs: 10,
  limit: 3,
};
const refused = (code: string, values: Record<string, unknown> = params) =>
  new GatewayApiError("Unprocessable Entity", code, detail, values);

const sentences: Record<string, string> = {
  invalid_request:
    "The task could not be saved, because something in it is not accepted. Check each field and try again.",
  invalid_schedule:
    "The schedule is not valid. Check the cron expression, or choose a preset under Repeat.",
  invalid_schedule_type:
    "This kind of schedule is not available here. Choose one under Repeat, or a one-time task.",
  invalid_timezone: "The timezone is not recognised. Check the Timezone field.",
  interval_too_short: "A task cannot repeat more often than every 5 minutes.",
  interval_too_long: "A task cannot repeat less often than every 2 hours.",
  once_in_past: "Choose a time in the future for this one-time task.",
  once_too_soon:
    "The time is too soon for this task to start. Choose a later time and try again.",
  once_time_passed:
    "The time for this one-time task has passed. Choose a new future time and try again.",
  invalid_context_mode: "Choose Fresh thread or Reuse thread.",
  reuse_thread_requires_thread:
    "Reuse thread needs a conversation. Enter its Thread ID, or choose Fresh thread.",
  thread_not_found:
    "That conversation was not found, or it is not yours. Check the Thread ID, or choose Fresh thread.",
  invalid_assistant: "This task names an agent that cannot be used.",
  unknown_assistant:
    "The agent this task names does not exist. It may have been deleted.",
  invalid_goal: "The goal is not accepted. It can have at most 600 characters.",
  goal_requires_fresh_thread:
    "A task with a goal has to start a fresh thread each time. Choose Fresh thread.",
  invalid_stop_condition:
    "The stop condition is not accepted. It can have at most 600 characters.",
  invalid_notification_group:
    "That group cannot be notified. Choose a connected group of your own.",
  invalid_max_runs:
    "The maximum number of runs has to be a whole number above zero.",
  end_at_in_past: "The end time has to be in the future.",
  end_at_before_first_run:
    "The end time comes before the first run. Set a later end time.",
  frequent_requires_limit:
    "A task that runs more often than once an hour needs an end time or a maximum number of runs, and this page cannot set either. Give the schedule a fixed minute, so that it runs at most once an hour.",
  max_runs_not_above_used:
    "This task has already run 7 times. Set the maximum number of runs above 7.",
  limits_exhausted:
    "This task has used all 10 of its runs, and this page cannot raise that number. Use Duplicate to make a new task.",
  task_not_found:
    "This task no longer exists. It may have been deleted. Reload the page to see your tasks.",
  task_running:
    "This task is running now. Try again when the run has finished.",
  run_queued:
    "A run of this task is waiting to start. Try again when it has finished, or press Pause to cancel the waiting run.",
  task_changed:
    "This task was changed somewhere else in the meantime. Reload the page and make your change again.",
  task_finished:
    "This task has finished. Press Resume to put it back on its schedule.",
  task_quota_exceeded:
    "The limit is 3 active scheduled tasks. Pause or delete a task, or wait for one to finish, and try again.",
  scheduler_not_running:
    "A new task cannot be created now. Nothing is running schedules here, so it would never run. Ask an administrator.",
  scheduler_unavailable:
    "Scheduled tasks are not available right now. Try again in a few minutes.",
  trigger_failed: "The task could not be started. Try again.",
};

const includesDetail = new Set([
  "invalid_request",
  "invalid_schedule",
  "trigger_failed",
]);

test.each(ui_codes)(
  "every contracted scheduled task refusal has localized copy for %s",
  (code) => {
    const en = scheduledTaskRefusal(
      refused(code),
      enUS.scheduledTasks.refusals,
      "en-US",
    );
    const zh = scheduledTaskRefusal(
      refused(code),
      zhCN.scheduledTasks.refusals,
      "zh-CN",
    );
    expect(en).toEqual({
      sentence: sentences[code],
      detail: includesDetail.has(code) ? detail : undefined,
    });
    expect(zh?.sentence).not.toBe(zhCN.scheduledTasks.refusals.generic);
    expect(zh?.sentence).toMatch(/[\u3400-\u9fff]/u);
    expect(zh?.detail).toBe(includesDetail.has(code) ? detail : undefined);
    for (const message of [en, zh]) {
      expect(message?.sentence?.trim()).toBeTruthy();
      expect(message?.sentence).not.toMatch(
        /\bHTTP\b|\bmax_runs\b|\bend_at\b|Unprocessable/,
      );
      expect(message?.sentence).not.toContain(code);
    }
  },
);

test("the end-time exhaustion refusal points to duplication in both languages", () => {
  const error = refused("limits_exhausted", { limit: "end_at" });
  expect(
    scheduledTaskRefusal(error, enUS.scheduledTasks.refusals, "en-US"),
  ).toEqual({
    sentence:
      "This task's end time has passed, and this page cannot change it. Use Duplicate to make a new task.",
    detail: undefined,
  });
  expect(
    scheduledTaskRefusal(error, zhCN.scheduledTasks.refusals, "zh-CN")
      ?.sentence,
  ).toContain("结束时间");
});

test.each(["", "a_future_refusal"])(
  "the fallback keeps uncategorized detail for %j",
  (code) => {
    expect(
      scheduledTaskRefusal(
        refused(code),
        enUS.scheduledTasks.refusals,
        "en-US",
      ),
    ).toEqual({
      sentence: enUS.scheduledTasks.refusals.generic,
      detail,
    });
  },
);
