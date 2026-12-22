import { describe, expect, it } from "@rstest/core";

import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import {
  describeTaskSchedule,
  scheduleClock,
  scheduleDay,
  taskGroups,
  taskResults,
  taskState,
  zonePlace,
} from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

const next = "2026-11-20T13:00:00Z";
const task: ScheduledTask = {
  id: "orders",
  title: "Review depot orders",
  prompt: "Check the register.",
  thread_id: null,
  context_mode: "fresh_thread_per_run",
  schedule_type: "cron",
  schedule_spec: { cron: "0 7 * * 1,2,3,4,5" },
  timezone: "America/Chicago",
  status: "enabled",
  next_run_at: next,
  last_run_at: null,
  last_run_id: null,
  last_thread_id: null,
  last_error: null,
  run_count: 0,
  created_at: next,
  updated_at: next,
};

describe("Scheduled task state", () => {
  it.each([
    [{}, "next"],
    [{ active_run_status: "queued" }, "waiting"],
    [{ active_run_status: "launching" }, "running"],
    [{ status: "running" }, "running"],
    [
      {
        latest_scheduled_run: {
          status: "failed",
          error: "Sample refusal",
          finished_at: next,
        },
      },
      "repeatFailure",
    ],
    [{ status: "paused" }, "paused"],
    [
      { status: "paused", last_error: "stopped by the agent in run sample" },
      "stoppedItself",
    ],
    [
      {
        status: "paused",
        last_error: "paused after 3 unmet scheduled goal runs",
      },
      "goalPause",
    ],
    [
      {
        status: "paused",
        last_error: "schedule can no longer be computed: time zone",
      },
      "schedulePause",
    ],
    [{ status: "completed", schedule_type: "once" }, "done"],
    [{ status: "completed" }, "finished"],
    [{ status: "failed" }, "failedOnce"],
    [{ status: "cancelled" }, "didNotRun"],
  ] as const)("classifies %j as %s", (overrides, expected) => {
    expect(taskState({ ...task, ...overrides })).toBe(expected);
  });

  it("keeps a failed schedule first and orders the rest by their dates", () => {
    const groups = taskGroups([
      { ...task, id: "paused", status: "paused" },
      {
        ...task,
        id: "ended-earlier",
        status: "completed",
        last_run_at: "2026-10-20T13:00:00Z",
      },
      { ...task, id: "soon" },
      { ...task, id: "later", next_run_at: "2027-11-20T13:00:00Z" },
      {
        ...task,
        id: "failure",
        latest_scheduled_run: {
          status: "failed",
          error: null,
          finished_at: next,
        },
      },
      { ...task, id: "ended-later", status: "failed", last_run_at: next },
      {
        ...task,
        id: "automatic",
        status: "paused",
        last_error: "paused after 3 unmet scheduled goal runs",
      },
    ]);
    expect(groups.active.map(({ id }) => id)).toEqual([
      "failure",
      "soon",
      "later",
    ]);
    expect(groups.paused.map(({ id }) => id)).toEqual(["automatic", "paused"]);
    expect(groups.finished.map(({ id }) => id)).toEqual([
      "ended-later",
      "ended-earlier",
    ]);
    expect(taskGroups([])).toEqual({ active: [], paused: [], finished: [] });
  });
});

describe("Scheduled task calendar and cadence", () => {
  const english = scheduledTaskOverviewTranslations("en-US");
  const chinese = scheduledTaskOverviewTranslations("zh-CN");
  it.each([
    ["0 8 * * *", "Every day at 8:00 AM"],
    ["0 7 * * 1,2,3,4,5", "Every weekday at 7:00 AM"],
    ["0 8 * * 1", "Every Monday at 8:00 AM"],
    ["0 8 * * 1,3,5", "Every Monday, Wednesday and Friday at 8:00 AM"],
    ["0 9 1 * *", "Every month on the 1st at 9:00 AM"],
    ["0 * * * *", "Every hour, on the hour"],
    ["15 * * * *", "Every hour at 15 minutes past"],
    ["0 8,13 * * 1-5", "A custom schedule (0 8,13 * * 1-5)"],
  ])("describes %s", (cron, expected) => {
    expect(
      describeTaskSchedule(
        { ...task, schedule_spec: { cron } },
        "en-US",
        english.schedule,
        String,
      ),
    ).toBe(expected);
  });
  it("keeps the short form for one-time rows and translates fixed cadences", () => {
    expect(
      describeTaskSchedule(
        { ...task, schedule_type: "once", schedule_spec: { run_at: next } },
        "en-US",
        english.schedule,
        String,
        true,
      ),
    ).toBe("Once");
    expect(
      describeTaskSchedule(
        {
          ...task,
          schedule_type: "interval",
          schedule_spec: { every_seconds: 7200 },
        },
        "en-US",
        english.schedule,
        String,
      ),
    ).toBe("Every 2 hours");
    expect(describeTaskSchedule(task, "zh-CN", chinese.schedule, String)).toBe(
      "每个工作日 7:00",
    );
  });
  it("uses the task's own date across midnight", () => {
    const now = new Date("2026-11-20T06:30:00Z");
    const future = "2026-11-20T13:30:00Z";
    const relative = (delta: -1 | 0 | 1) =>
      [english.yesterday, english.today, english.tomorrow][delta + 1]!;
    expect(scheduleDay(future, "en-US", "America/Chicago", relative, now)).toBe(
      "today",
    );
    expect(scheduleDay(future, "en-US", "America/Denver", relative, now)).toBe(
      "tomorrow",
    );
    expect(scheduleClock(future, "en-US", "America/Denver")).toBe("6:30 AM");
    expect(zonePlace("America/Denver")).toEqual({
      name: "Denver",
      hasCity: true,
    });
    expect(zonePlace("UTC")).toEqual({ name: "UTC", hasCity: false });
  });
});

describe("task results across independent refreshes", () => {
  const previous = "2026-11-18T14:00:00Z";
  const summary = {
    status: "failed" as const,
    finished_at: previous,
    error: "timed out",
  };
  const row = {
    id: "prior",
    task_id: task.id,
    thread_id: null,
    run_id: null,
    trigger: "scheduled" as const,
    scheduled_for: previous,
    started_at: previous,
    finished_at: previous,
    created_at: previous,
    attempt_count: 1,
    status: "success" as const,
    error: null,
  };
  it("never assigns an earlier failure to a subsequent trial absent from history", () => {
    expect(
      taskResults(
        { ...task, last_run_at: next, latest_scheduled_run: summary },
        [],
      ),
    ).toEqual({ failureTime: previous, failureThreadId: null, latest: null });
  });
  it("keeps a queue timeout separate from the last launch", () => {
    const failure = { ...summary, finished_at: next };
    expect(
      taskResults(
        { ...task, last_run_at: previous, latest_scheduled_run: failure },
        [],
      ).latest?.time,
    ).toBe(next);
  });
  it("does not use stale history after a later start", () => {
    expect(
      taskResults(
        {
          ...task,
          last_run_at: next,
          latest_scheduled_run: { ...summary, status: "success", error: null },
        },
        [row],
      ).latest,
    ).toBeNull();
  });
  it("prefers a newer scheduled failure that has no history row", () => {
    const failure = { ...summary, finished_at: next };
    const result = taskResults(
      { ...task, last_run_at: next, latest_scheduled_run: failure },
      [row],
    );
    expect(result.latest).toEqual({
      threadId: null,
      time: next,
      status: "failed",
      trigger: "scheduled",
      error: "timed out",
    });
  });
  it("uses a newer success while the list still shows a failure", () => {
    const result = taskResults({ ...task, latest_scheduled_run: summary }, [
      { ...row, started_at: next, finished_at: next },
    ]);
    expect(result.latest).toEqual({
      threadId: null,
      time: next,
      status: "success",
      trigger: "scheduled",
      error: null,
    });
  });
});
