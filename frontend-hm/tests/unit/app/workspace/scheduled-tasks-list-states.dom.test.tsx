import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const reader = rs.hoisted(() => ({ role: "admin" }));
const refusal = rs.hoisted(() => ({
  error: null as Error | null,
  reads: rs.fn(),
}));
const data = rs.hoisted(() => ({
  pending: false,
  error: false,
  failureMessage: "Synthetic list failure from the server.",
  tasks: [] as ScheduledTask[],
  runs: [] as ScheduledTaskRun[],
  selected: "",
  creating: false,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { system_role: reader.role } }),
}));
rs.mock("@/core/product/context", () => ({
  useProductIdentity: () => null,
}));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({ data: null }),
}));
rs.mock("@/components/ui/sidebar", () => ({ SidebarTrigger: () => null }));
rs.mock("@/components/workspace/scheduled-task-notices", () => ({
  useScheduledTaskListHeading: () => undefined,
}));

rs.mock("next/navigation", () => ({
  useSearchParams: () =>
    new URLSearchParams(
      data.creating
        ? { new: "1" }
        : data.selected
          ? { task: data.selected }
          : {},
    ),
  usePathname: () => "/workspace/scheduled-tasks",
  useRouter: () => ({
    push: rs.fn(),
    replace: rs.fn(),
    back: rs.fn(),
    prefetch: rs.fn(),
  }),
}));
rs.mock("@/core/features", () => ({
  useDocumentTitle: () => undefined,
  useFeatures: () => ({ data: 20 }),
  useBranding: () => ({
    administrator: false,
    providerName: null,
    profile: null,
  }),
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceHeader: () => null,
}));
rs.mock("@/core/scheduled-tasks/hooks", () => {
  const query = () => ({
    data: data.pending || data.error ? undefined : data.tasks,
    isPending: data.pending,
    isError: data.error,
    error: data.error ? new Error(data.failureMessage) : null,
    refetch: refusal.reads,
  });
  const mutation = () => ({ mutate: rs.fn(), isPending: false });
  return {
    useScheduledTasks: query,
    // A running scheduler, so this test sees the page without its
    // scheduling-is-off banner.
    useSchedulerState: () => ({
      data: { version: 1, running: true, configured: true, state: "running" },
      error: null,
    }),
    useThreadScheduledTasks: query,
    useTaskDestination: () => ({ data: null }),
    useScheduledTaskRuns: () => ({ data: data.runs }),
    useScheduledTaskNotices: () => ({ data: [], isSuccess: true }),
    useAcknowledgeScheduledTaskNotice: mutation,
    useCreateScheduledTask: mutation,
    useUpdateScheduledTask: mutation,
    useDeleteScheduledTask: mutation,
    usePauseScheduledTask: mutation,
    useResumeScheduledTask: mutation,
    useTriggerScheduledTask: () => ({
      isPending: false,
      mutate: (_: string, options: { onError: (error: Error) => void }) => {
        if (refusal.error) options.onError(refusal.error);
      },
    }),
  };
});

// The form for a new task: it saves what the list holds first.
rs.mock("@/components/workspace/scheduled-task-form", () => ({
  ScheduledTaskForm: (props: { onSaved: (task: ScheduledTask) => void }) => (
    <button
      type="button"
      onClick={() => {
        data.creating = false;
        data.selected = data.tasks[0]!.id;
        props.onSaved(data.tasks[0]!);
      }}
    >
      Save the new task
    </button>
  ),
}));

import ScheduledTasksPage from "@/app/workspace/scheduled-tasks/page";
import { GatewayApiError } from "@/core/api/errors";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";

function renderPage() {
  return render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <ScheduledTasksPage />
    </I18nContext.Provider>,
  );
}

afterEach(() => {
  cleanup();
  reader.role = "admin";
  data.pending = false;
  data.error = false;
  data.tasks = [];
  data.runs = [];
  data.selected = "";
  data.creating = false;
  refusal.error = null;
  refusal.reads.mockClear();
});

function selectActiveTask() {
  const stamp = "2026-11-20T13:00:00Z";
  data.selected = "review";
  data.tasks = [
    {
      id: data.selected,
      title: "Review the shipment",
      prompt: "Check the counts.",
      thread_id: null,
      last_thread_id: null,
      context_mode: "fresh_thread_per_run",
      status: "enabled",
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * *" },
      timezone: "UTC",
      next_run_at: stamp,
      last_run_at: stamp,
      last_run_id: "previous",
      last_error: "the task stopped before it finished",
      latest_scheduled_run: {
        status: "failed",
        error: "the task stopped before it finished",
        finished_at: stamp,
      },
      run_count: 1,
      created_at: stamp,
      updated_at: stamp,
    },
  ];
}

describe("Scheduled task list states", () => {
  it.each([true, false])(
    "keeps the list and details consistent for an interrupted last run (history first %s)",
    (historyFirst) => {
      selectActiveTask();
      const prior = data.tasks[0]!;
      const later = "2026-11-22T13:00:00Z";
      data.tasks = [
        {
          ...prior,
          status: "completed",
          next_run_at: null,
          schedule_type: historyFirst ? "once" : "cron",
          last_error: historyFirst ? null : "model_stream_interrupted",
          last_run_at: historyFirst ? prior.last_run_at : later,
          latest_scheduled_run: {
            status: "success",
            error: null,
            finished_at: prior.last_run_at,
          },
        },
      ];
      if (historyFirst)
        data.runs = [
          {
            id: "trial",
            task_id: prior.id,
            trigger: "manual",
            thread_id: "new-chat",
            run_id: "new-run",
            status: "unmet",
            error: "model_stream_interrupted",
            started_at: later,
            scheduled_for: later,
            finished_at: later,
            created_at: later,
            attempt_count: 1,
          },
        ];
      renderPage();
      const item = screen.getByTestId("scheduled-task-item-review");
      expect(item.textContent).toContain("Did not finish");
      expect(item.textContent).toContain("Nov 22");
      expect(screen.getByTestId("scheduled-task-detail").textContent).toContain(
        "The actions in that reply did not run.",
      );
    },
  );
  it.each(["admin", "member"])(
    "shows an empty list and a creation action for %s",
    (role) => {
      reader.role = role;
      renderPage();
      expect(screen.queryByTestId("scheduled-task-create-form")).toBeNull();
      expect(screen.getByText("No scheduled tasks yet")).toBeTruthy();
      expect(
        screen.getAllByRole("button", { name: "New task" }).length,
      ).toBeGreaterThan(0);
    },
  );

  it.each([20, 23])("uses the global limit for %d active tasks", (count) => {
    const stamp = "2026-11-20T13:00:00Z";
    const fixture: ScheduledTask = {
      id: "paused",
      title: "Compare the suppliers",
      prompt: "Read the current price list.",
      thread_id: null,
      last_thread_id: null,
      context_mode: "fresh_thread_per_run",
      status: "paused",
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * *" },
      timezone: "UTC",
      next_run_at: stamp,
      last_run_at: null,
      last_run_id: null,
      last_error: null,
      run_count: 0,
      created_at: stamp,
      updated_at: stamp,
    };
    data.selected = fixture.id;
    data.tasks = [
      fixture,
      ...Array.from({ length: count }, (_, index) => ({
        ...fixture,
        id: `shipment-${index}`,
        title: `Review shipment ${index + 1}`,
        status: "enabled" as const,
      })),
    ];
    renderPage();
    const copy = scheduledTaskOverviewTranslations("en-US");
    expect(screen.getByText(`${count} of 20`)).toBeTruthy();
    expect(
      screen.getByText(
        count === 20 ? copy.newLimit(20) : copy.overLimit(count, 20),
      ),
    ).toBeTruthy();
    expect(screen.getByText(copy.resumeLimit(count, 20))).toBeTruthy();
    expect(
      screen
        .getAllByRole<HTMLButtonElement>("button", { name: "New task" })
        .every((button) => button.disabled),
    ).toBe(true);
    expect(
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Resume",
      }).disabled,
    ).toBe(true);
  });

  const messages = scheduledTaskOverviewTranslations("en-US").pageRefusal;
  it.each([
    ["task_running", {}, messages.task_running],
    ["run_queued", {}, messages.run_queued],
    ["task_changed", {}, messages.task_changed],
    ["task_finished", {}, messages.task_finished],
    [
      "scheduler_not_running",
      {},
      messages.unavailable("Ask an administrator."),
    ],
    ["scheduler_unavailable", {}, messages.scheduler_unavailable],
    ["trigger_failed", {}, messages.trigger_failed],
    ["limits_exhausted", { limit: "end_at" }, messages.endTime],
    ["limits_exhausted", { max_runs: 12 }, messages.times(12)],
    ["task_quota_exceeded", { limit: 20 }, messages.quota(20)],
    [
      "other_test_failure",
      {},
      messages.other(enUS.pages.appName, "an administrator"),
    ],
    ["task_not_found", {}, scheduledTaskOverviewTranslations("en-US").taskGone],
  ] as const)("announces the safe refusal for %s", (code, params, text) => {
    reader.role = "member";
    selectActiveTask();
    refusal.error = new GatewayApiError(
      "A server failure",
      code,
      "Synthetic refusal text.",
      params,
    );
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    if (code === "task_not_found") {
      const gone = screen.getByRole("heading", { name: text });
      expect(document.activeElement).toBe(gone);
      expect(
        screen.getByRole("button", { name: "Show all tasks" }),
      ).toBeTruthy();
      expect(refusal.reads).toHaveBeenCalledOnce();
      return;
    }
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain(text);
    expect(alert.textContent).not.toContain("Synthetic refusal text.");
    expect(document.activeElement).toBe(alert);
    expect(Boolean(screen.queryByRole("button", { name: "Try again" }))).toBe(
      code === "trigger_failed",
    );
    if (code === "task_changed") expect(refusal.reads).toHaveBeenCalledOnce();
  });

  it.each([
    ["trigger_failed", true],
    ["invalid_request", true],
    ["invalid_schedule", true],
    ["invalid_schedule_type", false],
    ["unknown_refusal", true],
    ["task_changed", false],
  ] as const)(
    "controls administrator access to details for %s",
    (code, hasDetail) => {
      selectActiveTask();
      refusal.error = new GatewayApiError(
        "A server failure",
        code,
        "Synthetic refusal text.",
        {},
      );
      renderPage();
      fireEvent.click(screen.getByRole("button", { name: "Run now" }));

      const alert = screen.getByRole("alert");
      const disclosure = alert.querySelector("details");
      expect(Boolean(disclosure)).toBe(hasDetail);
      if (disclosure) {
        expect(disclosure.open).toBe(false);
        expect(disclosure.querySelector("summary")?.textContent).toBe(
          "Details",
        );
        expect(disclosure.querySelector("p")?.textContent).toBe(
          "Detail: Synthetic refusal text.",
        );
      } else {
        expect(alert.textContent).not.toContain("Synthetic refusal text.");
      }
      expect(document.activeElement).toBe(alert);
    },
  );

  it("names the loading rows", () => {
    data.pending = true;
    renderPage();
    const loading = screen.getByRole("status", {
      name: "Loading your scheduled tasks",
    });
    expect(loading.childElementCount).toBe(5);
    expect(screen.queryByText("No scheduled tasks yet")).toBeNull();
  });

  it.each(["admin", "member"])(
    "offers retry in the product's words after the list fails for %s",
    (role) => {
      reader.role = role;
      data.error = true;
      renderPage();
      const failure = screen.getByTestId("scheduled-task-load-error");
      expect(failure.textContent).toContain(
        "Your scheduled tasks could not be loaded. They are still saved, and they still run. Check your connection and try again.",
      );
      expect(failure.textContent).not.toContain(data.failureMessage);
      expect(screen.queryByText("No scheduled tasks yet")).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(refusal.reads).toHaveBeenCalledOnce();
    },
  );

  it.each([
    ["still names", 30_000, true],
    ["no longer names", 120_000, false],
  ])(
    "the list and the details %s a time that passed %i ms ago",
    (_name, ago, named) => {
      selectActiveTask();
      data.tasks = [
        {
          ...data.tasks[0]!,
          next_run_at: new Date(Date.now() - ago).toISOString(),
          last_error: null,
          latest_scheduled_run: {
            status: "success",
            error: null,
            finished_at: "2026-11-20T13:00:00Z",
          },
        },
      ];
      renderPage();
      const row = screen.getByTestId("scheduled-task-item-review");
      const item = row.textContent;
      const detail = screen.getByTestId("scheduled-task-detail").textContent;
      expect(item.includes("Next: ")).toBe(named);
      expect(item).not.toContain("Not running now");
      for (const line of row.querySelectorAll("[data-line]"))
        expect(line.textContent).not.toBe("");
      // Within a minute of it the details already say that it is due.
      expect(detail.includes("Due now.")).toBe(named);
      expect(detail).not.toContain("Runs next");
    },
  );

  it.each([
    ["names", 3_600_000, true],
    ["does not name", -3_600_000, false],
  ])(
    "after saving a new task %s its first run, %i ms from now",
    (_name, ahead, named) => {
      selectActiveTask();
      data.tasks = [
        {
          ...data.tasks[0]!,
          next_run_at: new Date(Date.now() + ahead).toISOString(),
        },
      ];
      data.creating = true;
      renderPage();
      fireEvent.click(
        screen.getByRole("button", { name: "Save the new task" }),
      );
      const detail = screen.getByTestId("scheduled-task-detail").textContent;
      expect(detail.includes("Scheduled. It runs first")).toBe(named);
    },
  );

  it("does not say a task will try again at a passed time", () => {
    selectActiveTask();
    data.tasks = [{ ...data.tasks[0]!, next_run_at: "2026-11-20T13:00:00Z" }];
    renderPage();
    const detail = screen.getByTestId("scheduled-task-detail").textContent;
    expect(detail).not.toMatch(/It will try again|Runs next/);
  });
});
