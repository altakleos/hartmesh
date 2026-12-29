import { afterEach, expect, rs, test } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createRef } from "react";

import { ScheduledTaskForm } from "@/components/workspace/scheduled-task-form";
import { GatewayApiError } from "@/core/api/errors";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { previewSchedule } from "@/core/scheduled-tasks/api";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

const create = rs.fn(),
  update = rs.fn();
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/scheduled-tasks/api", () => ({ previewSchedule: rs.fn() }));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useCreateScheduledTask: () => ({ mutate: create }),
  useUpdateScheduledTask: () => ({ mutate: update }),
}));
afterEach(() => {
  cleanup();
  rs.clearAllMocks();
});
const task: ScheduledTask = {
  id: "summary",
  title: "Count orders",
  prompt: "Show totals",
  thread_id: null,
  last_thread_id: null,
  context_mode: "fresh_thread_per_run",
  schedule_type: "cron",
  schedule_spec: { cron: "0 8 * * *" },
  timezone: "UTC",
  status: "enabled",
  next_run_at: null,
  last_run_at: null,
  last_run_id: null,
  last_error: null,
  run_count: 0,
  created_at: "2026-01-01",
  updated_at: "2026-01-01",
};
function form(
  editing: ScheduledTask | null = null,
  source: ScheduledTask | null = null,
  administrator = false,
) {
  const saved = rs.fn();
  render(
    <I18nContext.Provider
      value={{ locale: "en-US", t: enUS, setLocale: rs.fn() }}
    >
      <ScheduledTaskForm
        editing={editing}
        source={source}
        conversation={null}
        conversationTitle={null}
        suspended={false}
        administrator={administrator}
        cancel={rs.fn()}
        backRef={createRef()}
        showAll={rs.fn()}
        showCurrent={rs.fn()}
        onSaved={saved}
      />
    </I18nContext.Provider>,
  );
  return saved;
}
test("a copy whose words were edited no longer says that they are the source's", () => {
  form(null, task);
  fireEvent.change(screen.getByDisplayValue(task.prompt), {
    target: { value: "Count the returns" },
  });
  fireEvent.submit(screen.getByTestId("scheduled-task-create-form"));
  expect(create.mock.calls.at(-1)?.[0]).toMatchObject({
    words_from: { task_id: "summary", unaltered: [] },
  });
});
const change = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
test("new tasks read back each schedule and group their choices", () => {
  form();
  expect(document.activeElement?.textContent).toBe("New task");
  expect(
    screen.getByRole("radio", { name: "Repeats" }).hasAttribute("checked"),
  ).toBe(true);
  expect(
    screen.getByRole("radio", { name: "A new conversation each time" }),
  ).toBeDefined();
  expect(screen.getByTestId("schedule-preview").textContent).toContain(
    "Runs every day at 8:00 AM",
  );
  expect(screen.getByLabelText("Name")).toBeDefined();
  expect(screen.getByLabelText("What should HartMesh do?")).toBeDefined();
  change("How often", "weekly");
  const days = screen.getAllByRole("button", { pressed: true });
  expect(days).toHaveLength(1);
  fireEvent.click(days[0]!);
  click("Monday");
  expect(screen.getByTestId("schedule-preview").textContent).toContain(
    "every Monday at 8:00 AM",
  );
  change("How often", "monthly");
  change("Day of the month", "31");
  expect(
    screen.getByText("In a month with fewer than 31 days it does not run."),
  ).toBeDefined();
  expect(screen.getByTestId("schedule-preview").textContent).toContain(
    "every month on the 31st",
  );
  change("How often", "hourly");
  change("Minutes past the hour", "15");
  expect(screen.getByTestId("schedule-preview").textContent).toContain(
    "every hour at 15 minutes past",
  );
  expect(screen.queryByLabelText("Time")).toBeNull();
});
test("a chat's interval and bounds survive a name edit until another schedule is selected", () => {
  form({
    ...task,
    schedule_type: "interval",
    schedule_spec: { every_seconds: 1800 },
    max_runs: 5,
  });
  expect(screen.getByText("Edit the task")).toBeDefined();
  expect(screen.getByText("Every 30 minutes")).toBeDefined();
  expect(screen.getByText(/What this task stops at/)).toBeDefined();
  change("Name", "Totals");
  click("Save");
  expect(update.mock.calls[0]?.[0]).toEqual({
    title: "Totals",
    prompt: task.prompt,
    context_mode: task.context_mode,
    thread_id: null,
    schedule_type: "interval",
    schedule_spec: { every_seconds: 1800 },
    timezone: "UTC",
  });
  change("How often", "daily");
  click("Save");
  expect(update.mock.calls[1]?.[0].schedule_type).toBe("cron");
});
test("rearming clears the day, preserves the message and updates the same task", () => {
  form({
    ...task,
    schedule_type: "once",
    status: "completed",
    schedule_spec: { run_at: "2024-01-02T10:00:00Z" },
  });
  expect(screen.getByText("Schedule it again")).toBeDefined();
  expect(screen.getByLabelText<HTMLInputElement>("Day").value).toBe("");
  expect(screen.getByDisplayValue(task.prompt)).toBeDefined();
  change("Day", "2035-03-12");
  click("Schedule");
  expect(update.mock.calls[0]?.[0].schedule_type).toBe("once");
  expect(create).not.toHaveBeenCalled();
});
test("a copy is a draft with a new name", () => {
  form(null, task);
  expect(screen.getByDisplayValue("Count orders (copy)")).toBeDefined();
  expect(screen.getByDisplayValue(task.prompt)).toBeDefined();
  expect(create).not.toHaveBeenCalled();
});
test("custom schedules preview three server instants and hide raw refusals", async () => {
  rs.mocked(previewSchedule)
    .mockResolvedValueOnce([
      "2030-01-01T08:00:00Z",
      "2030-01-01T13:00:00Z",
      "2030-01-02T08:00:00Z",
    ])
    .mockRejectedValueOnce(
      new GatewayApiError("no", "invalid_schedule", "untranslated", {}),
    );
  form(task);
  change("How often", "custom");
  change("Cron expression", "0 8,13 * * 1-5");
  await waitFor(() =>
    expect(screen.getByTestId("schedule-preview").textContent).toContain(
      "The next three times:",
    ),
  );
  expect(
    screen.getByTestId("schedule-preview").textContent?.split(";"),
  ).toHaveLength(3);
  change("Cron expression", "bad");
  await screen.findByText(/This is not a schedule/);
  expect(screen.queryByText(/untranslated|The next three times/)).toBeNull();
  click("Save");
  expect(update).not.toHaveBeenCalled();
});
test("refusals retain the draft and focus the localized explanation", () => {
  update.mockImplementationOnce((_, handlers) =>
    handlers.onError(
      new GatewayApiError("Conflict", "invalid_timezone", "untranslated", {}),
    ),
  );
  form(task);
  change("Name", "Revised");
  click("Save");
  expect(screen.getByRole("alert").textContent).toBe(
    "This time zone is not recognised. Choose another under Change the time zone.",
  );
  expect(document.activeElement).toBe(screen.getByRole("alert"));
  expect(screen.getByDisplayValue("Revised")).toBeDefined();
});

test("changing between one-time and repeating replaces the schedule as a unit", () => {
  form(task);
  fireEvent.click(screen.getByRole("radio", { name: "Once" }));
  change("Day", "2035-04-17");
  change("Time", "11:45");
  click("Save");
  expect(update.mock.calls[0]?.[0].schedule_type).toBe("once");
  expect(Object.keys(update.mock.calls[0]?.[0].schedule_spec)).toEqual([
    "run_at",
  ]);
  cleanup();
  form({
    ...task,
    schedule_type: "once",
    schedule_spec: { run_at: "2035-04-17T11:45:00Z" },
  });
  fireEvent.click(screen.getByRole("radio", { name: "Repeats" }));
  change("Time", "06:30");
  click("Save");
  expect(update.mock.calls[1]?.[0].schedule_type).toBe("cron");
  expect(update.mock.calls[1]?.[0].schedule_spec).toEqual({
    cron: "30 6 * * *",
  });
});

test("a quarter-hour expression can be saved after the preview", async () => {
  rs.mocked(previewSchedule).mockResolvedValueOnce([
    "2030-05-03T08:00:00Z",
    "2030-05-03T08:15:00Z",
    "2030-05-03T08:30:00Z",
  ]);
  form(task);
  change("How often", "custom");
  change("Cron expression", "*/15 * * * *");
  click("Save");
  expect(update).not.toHaveBeenCalled();
  await screen.findByText(/The next three times/);
  await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
  expect(update.mock.calls[0]?.[0].schedule_spec).toEqual({
    cron: "*/15 * * * *",
  });
});
test("a connection failure keeps all the submitted values for retry", () => {
  update.mockImplementationOnce((_, h) => h.onError(new TypeError("offline")));
  form(task);
  change("Name", "Totals");
  click("Save");
  expect(screen.getByRole("alert").textContent).toMatch(/^It was not saved/);
  click("Try again");
  expect(update).toHaveBeenCalledTimes(2);
  expect(update.mock.calls[1]?.[0]).toEqual(update.mock.calls[0]?.[0]);
});
test.each([
  "invalid_request",
  "invalid_schedule",
  "invalid_schedule_type",
  "invalid_timezone",
  "interval_too_short",
  "interval_too_long",
  "invalid_context_mode",
  "reuse_thread_requires_thread",
  "thread_not_found",
  "invalid_assistant",
  "unknown_assistant",
  "invalid_goal",
  "goal_requires_fresh_thread",
  "invalid_stop_condition",
  "invalid_notification_group",
  "invalid_max_runs",
  "end_at_in_past",
  "end_at_before_first_run",
  "frequent_requires_limit",
  "max_runs_not_above_used",
  "once_in_past",
  "once_time_passed",
  "once_too_soon",
  "scheduler_not_running",
  "task_quota_exceeded",
  "task_not_found",
  "task_running",
  "run_queued",
  "task_changed",
  "task_finished",
  "limits_exhausted",
  "scheduler_unavailable",
  "unknown",
  "synth",
])(
  "the form retains the draft for %s and limits server detail to administrators",
  (code) => {
    for (const administrator of [false, true]) {
      const error = new GatewayApiError(
        "Conflict",
        code === "synth" ? "" : code,
        "Raw detail",
        {
          min_seconds: 300,
          max_seconds: 7200,
          max_chars: 600,
          used: 7,
          max_runs: 10,
          limit: 3,
        },
        code === "synth" ? 501 : 409,
      );
      update.mockImplementationOnce((_, h) => h.onError(error));
      form(task, null, administrator);
      change("Name", "Draft");
      click("Save");
      const alert = screen.getByRole("alert");
      expect(document.activeElement).toBe(alert);
      expect(screen.getByDisplayValue("Draft")).toBeDefined();
      expect(screen.getByDisplayValue(task.prompt)).toBeDefined();
      const details = alert.querySelector("details");
      if (
        administrator &&
        ["invalid_request", "invalid_schedule", "unknown"].includes(code)
      ) {
        expect(details?.open).toBe(false);
        expect(details?.textContent).toContain("Raw detail");
      } else expect(alert.textContent).not.toContain("Raw detail");
      expect(alert.querySelector("p")?.textContent).toBeTruthy();
      if (code === "synth")
        expect(alert.textContent).toBe(enUS.scheduledTasks.editor.synth);
      if (code === "task_not_found")
        expect(
          screen.getByRole("button", { name: "Show all tasks" }),
        ).toBeDefined();
      if (code === "task_changed")
        expect(
          screen.getByRole("button", { name: "Show it as it is now" }),
        ).toBeDefined();
      cleanup();
    }
  },
);

test("a copy names the task its words were taken from", () => {
  form(null, task);
  fireEvent.submit(screen.getByTestId("scheduled-task-create-form"));
  expect(create.mock.calls[0]?.[0]).toMatchObject({
    words_from: { task_id: "summary", unaltered: ["words"] },
  });
});
