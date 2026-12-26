import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen, within } from "@testing-library/react";
import { createRef } from "react";

import {
  ScheduledTaskDetails,
  TaskOverviewActions,
} from "@/components/workspace/scheduled-task-details";
import { I18nContext } from "@/core/i18n/context";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import { taskOverview } from "@/core/scheduled-tasks/task-overview";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";

const last = "2026-10-16T13:00:00Z";
const due = "2026-10-18T13:00:00Z";
// Read when the next time is still to come, and no day is "today".
beforeEach(() => {
  rs.useFakeTimers({ toFake: ["Date"] });
  rs.setSystemTime(new Date("2026-10-01T13:00:00Z"));
});
afterEach(() => {
  rs.useRealTimers();
});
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
    stateOverride = "",
    schedulerNotice = "",
    locale = "en-US" as "en-US" | "zh-CN",
  } = {},
) {
  const item = { ...task, ...overrides };
  const heading = createRef<HTMLHeadingElement>();
  const overview = taskOverview(item, history);
  const actions = (
    <TaskOverviewActions
      overview={overview}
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
        overview={overview}
        stateOverride={stateOverride || undefined}
        schedulerNotice={schedulerNotice || undefined}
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

it.each([
  [
    "failed",
    "the model's reply was interrupted before its tool calls could run, so the task stopped before it finished",
  ],
  ["unmet", "model_stream_interrupted"],
] as const)(
  "shows the reason for a %s interrupted run and directs the reader to earlier results",
  (status, error) => {
    detail(
      { status: "failed", schedule_type: "once", last_error: error },
      {
        history: [
          {
            id: "run-1",
            task_id: task.id,
            trigger: "scheduled",
            thread_id: "warehouse-chat",
            run_id: "record",
            status,
            scheduled_for: last,
            started_at: last,
            finished_at: last,
            created_at: last,
            attempt_count: 1,
            summary: "One receipt matched.",
            error,
          },
        ],
      },
    );
    const block = screen.getByRole("status").parentElement!;
    expect(block.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(
      within(block).queryByRole("button", {
        name: /Run now|Schedule it again/,
      }),
    ).toBeNull();
    expect(
      within(block).getByRole("link", { name: "Open the conversation" }),
    ).toBeTruthy();
    expect(screen.getByRole("listitem").textContent).toContain(
      "One receipt matched.",
    );
    if (status === "unmet") {
      const historyLink = within(screen.getByRole("listitem")).getByRole(
        "link",
        { name: /Interrupted, goal not reached/ },
      );
      expect(historyLink.textContent).not.toContain("Finished");
      expect(historyLink.getAttribute("aria-describedby")).toBeTruthy();
    }
    expect(screen.getByRole("listitem").textContent).toContain(
      "The actions in that reply did not run.",
    );
  },
);

it("keeps a prior scheduled success from hiding a newer interrupted goal", () => {
  detail({
    last_error: "model_stream_interrupted",
    latest_scheduled_run: {
      status: "success",
      error: null,
      finished_at: "2026-10-15T13:00:00Z",
    },
  });
  expect(screen.getByRole("status").textContent).toContain(
    "The actions in that reply did not run.",
  );
  expect(screen.getByRole("status").textContent).not.toContain(", done.");
});

it.each([
  { status: "enabled", schedule_type: "cron" },
  { status: "completed", schedule_type: "once" },
  { status: "completed", schedule_type: "cron" },
] as const)(
  "opens the newer interrupted trial when the task summary still shows success (%j)",
  (overrides) => {
    detail(
      {
        ...overrides,
        latest_scheduled_run: {
          status: "success",
          error: null,
          finished_at: last,
        },
      },
      {
        history: [
          {
            id: "later",
            task_id: task.id,
            trigger: "manual",
            thread_id: "interrupted-chat",
            run_id: "trial",
            status: "unmet",
            summary:
              "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
            error: "model_stream_interrupted",
            started_at: due,
            scheduled_for: due,
            finished_at: due,
            created_at: due,
            attempt_count: 1,
          },
        ],
      },
    );
    const block = screen.getByRole("status").parentElement!;
    expect(block.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(block.textContent).not.toMatch(/, done\.|Done\.|Finished\./);
    expect(block.textContent).toContain("Oct 18");
    expect(screen.getByRole("listitem").textContent).not.toContain(
      "Its planned actions",
    );
    expect(
      within(screen.getByRole("listitem")).getByRole("link", {
        name: /Interrupted, goal not reached .*started by you/,
      }),
    ).toBeTruthy();
    expect(
      within(block)
        .getByRole("link", { name: "Open the conversation" })
        .getAttribute("href"),
    ).toBe("/workspace/chats/interrupted-chat");
  },
);

it("keeps an earlier interrupted occurrence from linking to a newer launch", () => {
  detail({
    latest_scheduled_run: {
      status: "failed",
      error:
        "the model's reply was interrupted before its tool calls could run, so the task stopped before it finished",
      finished_at: last,
    },
    last_run_at: due,
    last_thread_id: "unconfirmed-manual-trial",
  });
  const block = screen.getByRole("status").parentElement!;
  expect(block.textContent).toContain("The actions in that reply did not run.");
  expect(
    within(block).queryByRole("link", { name: "Open the conversation" }),
  ).toBeNull();
});

it.each(["Saved.", "Scheduled. Try it now."])(
  "replaces “%s” when the next scheduled goal is interrupted, even while history is pending",
  (stateOverride) => {
    detail(
      {
        last_error: "model_stream_interrupted",
        last_run_at: due,
        next_run_at: "2026-10-19T13:00:00Z",
        latest_scheduled_run: {
          status: "failed",
          error: "prior failure",
          finished_at: last,
        },
      },
      { stateOverride },
    );
    const status = screen.getByRole("status");
    expect(status.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(status.textContent).toContain("Oct 18");
    expect(status.textContent).not.toContain("Oct 16");
    expect(status.textContent).not.toContain(stateOverride);
    expect(
      within(status.parentElement!)
        .getByRole("link", { name: "Open the conversation" })
        .getAttribute("href"),
    ).toBe("/workspace/chats/warehouse-chat");
  },
);

it("uses the interrupted occurrence date when a previous failure was the last one in the scheduled summary", () => {
  detail({
    last_error: "model_stream_interrupted",
    last_run_at: due,
    next_run_at: "2026-10-19T13:00:00Z",
    latest_scheduled_run: {
      status: "failed",
      error: "timed out",
      finished_at: last,
    },
  });
  expect(screen.getByRole("status").textContent).toContain("Oct 18");
});

const interruptedReplyError =
  "the model's reply was interrupted before its tool calls could run, so the task stopped before it finished";

it.each([
  [{ end_at: "2026-10-16T13:01:00Z" }, "It reached the last day it was given."],
  [
    { max_runs: 4, automatic_runs_used: 4 },
    "It has run the 4 times it was given.",
  ],
  [
    { max_runs: 4, automatic_runs_used: 4, end_at: due },
    "The schedule has ended.",
  ],
  [
    { max_runs: 4, automatic_runs_used: 4, end_at: "2026-10-16T13:01:00Z" },
    "The schedule has ended.",
  ],
] as const)(
  "shows the finished schedule (%j) alongside the interrupted final run",
  (bounds, explanation) => {
    const finished = "2026-10-16T13:02:00Z";
    detail(
      {
        ...bounds,
        status: "completed",
        next_run_at: null,
        updated_at: finished,
        last_error: interruptedReplyError,
        latest_scheduled_run: {
          status: "failed",
          error: interruptedReplyError,
          finished_at: finished,
        },
      },
      { stateOverride: "Saved." },
    );
    const status = screen.getByRole("status");
    expect(status.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(status.textContent).toContain(explanation);
    expect(status.textContent).not.toMatch(
      /Runs next|try again|Saved\.|Done\./,
    );
    const block = within(status.parentElement!);
    expect(
      block
        .getByRole("link", { name: "Open the conversation" })
        .getAttribute("href"),
    ).toBe("/workspace/chats/warehouse-chat");
    expect(block.queryByRole("button")).toBeNull();
  },
);

it("keeps the run limit and scheduler warning when an interrupted goal has no scheduled summary", () => {
  detail(
    {
      status: "completed",
      next_run_at: null,
      max_runs: 4,
      automatic_runs_used: 4,
      goal_objective: "Match the receipts",
      last_error: "model_stream_interrupted",
    },
    { schedulerNotice: "Scheduled tasks are switched off here." },
  );
  expect(
    screen.getByText("Scheduled tasks are switched off here."),
  ).toBeTruthy();
  const status = screen.getByRole("status");
  expect(status.textContent).toContain(
    "The actions in that reply did not run.",
  );
  expect(status.textContent).toContain("It has run the 4 times it was given.");
  expect(status.textContent).not.toContain("last day");
});

it.each([
  ["stopped by the agent in run record", "Stopped itself", ["Resume"]],
  [
    "schedule can no longer be computed: time zone",
    "it can no longer work out when to run it",
    ["Edit"],
  ],
  [
    "paused after 3 unmet scheduled goal runs",
    "It missed its goal three times",
    ["Edit", "Resume"],
  ],
  [null, "It will not run until you resume it.", ["Resume"]],
] as const)(
  "keeps the schedule pause (%s) alongside the interrupted occurrence",
  (last_error, explanation, controls) => {
    detail({
      status: "paused",
      last_error,
      stop_condition: "All receipts match",
      latest_scheduled_run: {
        status: "failed",
        error: interruptedReplyError,
        finished_at: last,
      },
    });
    const status = screen.getByRole("status");
    expect(status.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(status.textContent).toContain(explanation);
    expect(status.textContent).not.toMatch(
      /Runs next|try again|stopped by the agent in run/,
    );
    if (last_error?.startsWith("stopped by the agent")) {
      expect(status.textContent).toContain("All receipts match");
      expect(status.textContent).not.toMatch(/stopped itself .* at/i);
    }
    const targets = [
      ...status.parentElement!.querySelectorAll("a[href],button"),
    ];
    expect(targets.map((target) => target.textContent)).toEqual([
      "Open the conversation",
      ...controls,
    ]);
    expect(targets[0]?.getAttribute("href")).toBe(
      "/workspace/chats/warehouse-chat",
    );
    expect(targets[0]?.getAttribute("data-variant")).toBe("default");
    for (const control of targets.slice(1))
      expect(control.getAttribute("data-variant")).toBe("outline");
  },
);

it.each([
  ["stopped by the agent in run record", "Stopped itself"],
  ["paused after 3 unmet scheduled goal runs", "missed its goal three times"],
] as const)("separates the later trial from %s", (last_error, reason) => {
  detail(
    {
      status: "paused",
      last_error,
      last_run_id: "trial",
      last_run_at: due,
      stop_condition: "All receipts match",
    },
    {
      history: [
        {
          id: "manual",
          task_id: task.id,
          trigger: "manual",
          status: "unmet",
          error: "model_stream_interrupted",
          thread_id: "trial-chat",
          run_id: "trial",
          scheduled_for: due,
          started_at: due,
          finished_at: due,
          created_at: due,
          attempt_count: 1,
        },
      ],
    },
  );
  const status = screen.getByRole("status");
  expect(status.textContent).toContain(
    "The actions in that reply did not run.",
  );
  expect(status.textContent).toContain(reason);
  expect(status.textContent).not.toMatch(
    /(stopped itself|paused this task) .*Oct 18/i,
  );
  expect(
    within(status.parentElement!).getByRole("link").getAttribute("href"),
  ).toBe("/workspace/chats/trial-chat");
});
