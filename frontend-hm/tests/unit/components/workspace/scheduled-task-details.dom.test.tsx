import { afterEach, describe, expect, it } from "@rstest/core";
import { cleanup, render, screen, within } from "@testing-library/react";
import { createRef } from "react";

import {
  ScheduledTaskDetails,
  TaskOverviewActions,
} from "@/components/workspace/scheduled-task-details";
import { I18nContext } from "@/core/i18n/context";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";

const last = "2026-10-16T13:00:00Z";
const due = "2026-10-18T13:00:00Z";
const task: ScheduledTask = {
  id: "inventory",
  title: "Check the warehouse register",
  prompt: "Read the receipt numbers at the end of the register.",
  context_mode: "fresh_thread_per_run",
  thread_id: null,
  last_thread_id: "warehouse-chat",
  status: "enabled",
  schedule_type: "cron",
  schedule_spec: { cron: "0 8 * * *" },
  timezone: "America/Chicago",
  last_run_at: last,
  last_run_id: "record",
  next_run_at: due,
  last_error: null,
  run_count: 4,
  created_at: last,
  updated_at: last,
};

function detail(
  overrides: Partial<ScheduledTask> = {},
  {
    administrator = false,
    history = [] as ScheduledTaskRun[],
    locale = "en-US" as "en-US" | "zh-CN",
  } = {},
) {
  const item = { ...task, ...overrides };
  const heading = createRef<HTMLHeadingElement>();
  const actions = (
    <TaskOverviewActions
      task={item}
      runId={item.last_thread_id ?? null}
      schedulerAllows
      resumeLimit={null}
      actionPending={false}
      activate={() => undefined}
      focusOpen={createRef<HTMLAnchorElement>()}
      focusResume={createRef<HTMLButtonElement>()}
    />
  );
  return render(
    <I18nContext.Provider
      value={{
        locale,
        t: (locale === "zh-CN" ? createZhCN : createEnUS)("Stock Desk"),
        setLocale: () => undefined,
      }}
    >
      <ScheduledTaskDetails
        task={item}
        history={history}
        hasOlder={false}
        showOlder={() => undefined}
        heading={heading}
        administrator={administrator}
        provider={administrator ? "Harbor Support" : undefined}
        conversationTitle={null}
        actions={actions}
        footer={null}
      />
    </I18nContext.Provider>,
  );
}

afterEach(cleanup);

describe("Scheduled task state blocks", () => {
  for (const [locale, copy] of [
    ["en-US", createEnUS("Stock Desk").chatModels],
    ["zh-CN", createZhCN("Stock Desk").chatModels],
  ] as const) {
    const english = createEnUS("Stock Desk");
    const stored =
      english.scheduledTasks.outcome.errors.service_asked_nobody!.replace(
        "{vendor}",
        "Valley",
      );
    const localized = locale === "en-US" ? english : createZhCN("Stock Desk");
    for (const [error, expected] of [
      ["model unavailable during task", copy.scheduledFailure],
      ["task message rejected by: Copper", copy.notAccepted("Copper")],
      [
        stored,
        localized.scheduledTasks.outcome.errors.service_asked_nobody!.replace(
          "{vendor}",
          "Valley",
        ),
      ],
    ] as const) {
      it.each([false, true])(
        `${locale} explains ${error} in both places for administrator=%s`,
        (administrator) => {
          const history: ScheduledTaskRun[] = [
            {
              id: "record",
              task_id: task.id,
              trigger: "scheduled",
              thread_id: null,
              run_id: "failed",
              status: "failed",
              scheduled_for: last,
              started_at: last,
              finished_at: last,
              created_at: last,
              attempt_count: 1,
              error,
            },
          ];
          detail(
            {
              latest_scheduled_run: {
                status: "failed",
                error,
                finished_at: last,
              },
            },
            { administrator, history, locale },
          );
          expect(screen.getByRole("status").textContent).toContain(expected);
          expect(
            screen.getByTestId("scheduled-task-run-list").textContent,
          ).toContain(expected);
          if (error === stored && locale === "en-US") {
            expect(
              screen
                .getByTestId("scheduled-task-run-list")
                .textContent?.split(error),
            ).toHaveLength(2);
          } else {
            expect(document.body.textContent).not.toContain(error);
          }
        },
      );
    }
  }
  it.each([
    [{}, /Runs next/, []],
    [{ active_run_status: "queued" }, /Waiting to start/, []],
    [
      { active_run_status: "running" },
      /Running now/,
      ["Open the conversation"],
    ],
    [{ status: "paused" }, /Paused\./, ["Resume"]],
    [
      {
        status: "paused",
        last_error: "stopped by the agent in run fixture",
        stop_condition: "The count agrees",
      },
      /It stopped itself/,
      ["Open the conversation", "Resume"],
    ],
    [
      {
        status: "paused",
        last_error: "paused after 3 unmet scheduled goal runs",
      },
      /Stock Desk paused this task/,
      ["Open the conversation", "Edit", "Resume"],
    ],
    [
      {
        status: "paused",
        last_error: "schedule can no longer be computed: zone",
      },
      /it can no longer work out when to run it/,
      ["Edit"],
    ],
    [
      { status: "completed", max_runs: 4, automatic_runs_used: 4 },
      /Finished\. It has run the 4 times/,
      ["Open the conversation"],
    ],
    [
      { status: "completed", schedule_type: "once" },
      /Done\. It ran/,
      ["Open the conversation", "Schedule it again"],
    ],
    [
      {
        status: "failed",
        schedule_type: "once",
        last_error: "the task stopped before it finished",
      },
      /It did not finish/,
      ["Run now", "Schedule it again", "Open the conversation"],
    ],
    [
      { status: "cancelled", schedule_type: "once", last_thread_id: null },
      /It did not run/,
      ["Run now", "Schedule it again"],
    ],
  ] as const)(
    "draws the matching state and controls for %j",
    (options, heading, names) => {
      detail(options);
      const block = screen.getByRole("status").parentElement!;
      expect(block.textContent).toMatch(heading);
      const targets = [...block.querySelectorAll("button, a[href]")];
      expect(targets.map((target) => target.textContent)).toEqual(names);
    },
  );

  it.each([
    [
      "the task did not finish within 15 minutes; execution retirement was unconfirmed at timeout",
      "It was still working after 15 minutes, the longest a task may work here.",
    ],
    [
      "interrupted: gateway restarted before the run reached a terminal state",
      "Stock Desk restarted while it was working.",
    ],
    [
      "interrupted: the owning gateway stopped renewing its run lease",
      "Stock Desk restarted while it was working.",
    ],
    [
      "scheduled task queue wait timeout exceeded",
      "It waited too long behind other tasks and was given up.",
    ],
    [
      "scheduled task was paused while queued",
      "It was waiting to start when the task was paused.",
    ],
    [
      "run was interrupted before completion",
      "It was stopped before it finished.",
    ],
    [
      "the task stopped before it finished",
      "It was stopped before it finished.",
    ],
    [
      "no sandbox was free when the task ran, so its tools did not run",
      "Stock Desk was busy with other work, so the task's tools could not run.",
    ],
    [
      "the task kept repeating the same action, so it was stopped before it finished",
      "It kept repeating the same step, so it was stopped.",
    ],
    [
      "the task used up the amount of text it is allowed, so it stopped before it finished",
      "It had more to read and write than one task may, so it stopped.",
    ],
    [
      "the model declined to go on, so the task stopped before it finished",
      "Stock Desk would not go on with what it was asked, so it stopped.",
    ],
    [
      "the model's answer was cut off at its length limit, so the task stopped before it finished",
      "Its answer was too long and was cut off.",
    ],
    [
      "the task asked for more helpers than it is allowed, so the work they would have done was not done",
      "It tried to split the work into more parts than a task may, so some of it was not done.",
    ],
    [
      "Thread fixture-thread not found",
      "The conversation it answers in is gone.",
    ],
  ])("uses the product explanation for %s", (error, expected) => {
    detail(
      { latest_scheduled_run: { status: "failed", error, finished_at: last } },
      { administrator: true },
    );
    expect(screen.getByRole("status").textContent).toContain(expected);
    expect(screen.getByRole("status").parentElement?.textContent).not.toContain(
      error,
    );
  });

  it.each([false, true])(
    "limits unknown failure detail for administrator=%s",
    (administrator) => {
      const error = "The warehouse test receipt was invalid.";
      detail(
        {
          latest_scheduled_run: { status: "failed", error, finished_at: last },
        },
        { administrator },
      );
      const block = screen.getByRole("status").parentElement!;
      expect(block.textContent).toContain(
        "Something went wrong while it was working.",
      );
      expect(Boolean(within(block).queryByText(`Detail: ${error}`))).toBe(
        administrator,
      );
    },
  );

  it("keeps the scheduled failure and identifies the later completed manual attempt", () => {
    const error = "the task stopped before it finished";
    detail(
      { latest_scheduled_run: { status: "failed", error, finished_at: last } },
      {
        history: [
          {
            id: "later",
            task_id: task.id,
            trigger: "manual",
            thread_id: "another-chat",
            run_id: "later-run",
            status: "success",
            scheduled_for: due,
            started_at: due,
            finished_at: due,
            created_at: due,
            attempt_count: 1,
            summary: "The receipt numbers match.",
            error: null,
          },
        ],
      },
    );
    const status = screen.getByRole("status");
    expect(status.textContent).toMatch(/It did not finish/);
    expect(status.textContent).toMatch(
      /You ran it yourself .* and it finished\./,
    );
  });
});
