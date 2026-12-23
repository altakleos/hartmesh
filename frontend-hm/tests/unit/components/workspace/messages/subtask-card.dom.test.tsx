import { afterEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { useEffect } from "react";

import { SubtaskCard } from "@/components/workspace/messages/subtask-card";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { updateLocalSettings } from "@/core/settings/store";
import { fetchSubtaskSteps } from "@/core/tasks/api";
import {
  SubtasksProvider,
  useSubtaskContext,
  useUpdateSubtask,
} from "@/core/tasks/context";
import { parseSubtaskResult } from "@/core/tasks/subtask-result";
import type { Subtask } from "@/core/tasks/types";

import { FlipDisplay as StaticFlipDisplay } from "../../../helpers/flip-display";

rs.mock("@/core/features/hooks", () => ({
  useWorkspacePresentation: () => ({ technicalScreens: true }),
}));
rs.mock("@/components/workspace/flip-display", () => ({
  FlipDisplay: (props: Parameters<typeof StaticFlipDisplay>[0]) => (
    <StaticFlipDisplay {...props} />
  ),
}));
rs.mock("@/core/tasks/api", () => ({ fetchSubtaskSteps: rs.fn() }));
afterEach(() => {
  cleanup();
  rs.clearAllMocks();
});

function setup(history = false, initial: Partial<Subtask> = {}) {
  let publish!: ReturnType<typeof useUpdateSubtask>;
  let read!: () => Subtask;
  function Messages() {
    const update = useUpdateSubtask();
    const { tasks, tasksRef, setTasks } = useSubtaskContext();
    useEffect(() => {
      setTasks({
        "task-1": {
          id: "task-1",
          description: "Research",
          prompt: "Find sources",
          subagent_type: "researcher",
          status: "in_progress",
          ...initial,
        },
      });
    }, [setTasks]);
    useEffect(() => {
      publish = update;
      read = () => tasksRef.current["task-1"]!;
    });
    return tasks["task-1"] ? (
      <SubtaskCard
        taskId="task-1"
        threadId={history ? "thread-1" : undefined}
        runId={history ? "run-1" : undefined}
        isLoading
      />
    ) : null;
  }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(["models"], {
    models: [],
    token_usage: { enabled: true },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <SubtasksProvider>
          <Messages />
        </SubtasksProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  return {
    ...view,
    publish: (task: Partial<Subtask> & { id: string }) => publish(task),
    read: () => read(),
    complete: () =>
      publish({
        id: "task-1",
        description: "Research the topic",
        prompt: "Find and compare reliable sources",
      }),
  };
}

it("merges a delayed history backfill with live steps after argument synchronization", async () => {
  let finishBackfill!: (steps: NonNullable<Subtask["steps"]>) => void;
  rs.mocked(fetchSubtaskSteps).mockImplementation(
    () =>
      new Promise((resolve) => {
        finishBackfill = resolve;
      }),
  );
  const view = setup(true);
  fireEvent.click(screen.getByRole("button"));
  expect(fetchSubtaskSteps).toHaveBeenCalledWith("thread-1", "run-1", "task-1");
  const live = {
    kind: "tool" as const,
    message_index: 2,
    text: "live",
    tool_name: "web_search",
  };
  const historical = {
    kind: "tool" as const,
    message_index: 1,
    text: "history",
    tool_name: "read_file",
  };
  await act(async () => view.publish({ id: "task-1", steps: [live] }));
  await act(async () => view.complete());
  await act(async () => finishBackfill([historical]));
  expect(view.read().steps).toEqual([historical, live]);
  expect(view.container.textContent).toContain("read_file");
  expect(view.container.textContent).toContain("web_search");
  expect(view.container.textContent).toContain(
    "Find and compare reliable sources",
  );
});

it("keeps full live steps when a delayed backfill contains truncated copies", async () => {
  let finishBackfill!: (steps: NonNullable<Subtask["steps"]>) => void;
  rs.mocked(fetchSubtaskSteps).mockImplementation(
    () =>
      new Promise((resolve) => {
        finishBackfill = resolve;
      }),
  );
  const view = setup(true);
  fireEvent.click(screen.getByRole("button"));
  expect(fetchSubtaskSteps).toHaveBeenCalledWith("thread-1", "run-1", "task-1");
  const historical = {
    kind: "tool" as const,
    message_index: 1,
    text: "history",
    tool_name: "read_file",
  };
  const live = {
    kind: "ai" as const,
    message_index: 2,
    text: `${"x".repeat(8192)} live reasoning tail`,
    tool_calls: [{ name: "web_search", args: { query: "sources" } }],
  };
  await act(async () => view.publish({ id: "task-1", steps: [live] }));
  expect(view.container.textContent).toContain("live reasoning tail");

  // Persisted steps are bounded; a late response must only fill missing indices.
  await act(async () =>
    finishBackfill([
      historical,
      { ...live, text: live.text.slice(0, 8192), truncated: true },
    ]),
  );
  expect(view.read().steps).toEqual([historical, live]);
  expect(screen.getAllByText("read_file")).toHaveLength(1);
  expect(view.container.textContent).toContain("live reasoning tail");
});

it.each([
  "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
  "这条回复中断了，回复中计划的操作没有执行。继续前，请先检查此前的结果。",
])(
  "shows the interruption once and retains earlier findings when the saved brief includes %s",
  (notice) => {
    const view = setup(false, {
      status: "completed",
      stopReason: "model_stream_interrupted",
      result: "Earlier finding: two receipts matched.\n\n" + notice,
      modelName: "Model with an unusually long name",
      usage: { inputTokens: 12340, outputTokens: 5, totalTokens: 12345 },
    });
    const trigger = screen.getByRole("button", { name: /Interrupted/ });
    expect(view.container.textContent).not.toContain("Subtask completed");
    fireEvent.click(trigger);
    expect(view.container.textContent).not.toContain(notice);
    expect(view.container.textContent).toContain(
      "The actions in that reply did not run.",
    );
    expect(view.container.textContent).toContain(
      "Earlier finding: two receipts matched.",
    );
    expect(view.container.textContent).not.toContain("Subtask completed");
  },
);

it("keeps a notice quoted in an earlier finding intact", () => {
  const quotation =
    "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.";
  const view = setup(false, {
    status: "completed",
    stopReason: "model_stream_interrupted",
    result: quotation + "\n\nEarlier finding.\n\n" + quotation,
  });
  fireEvent.click(screen.getByRole("button"));
  expect(view.container.textContent?.split(quotation)).toHaveLength(2);
  expect(view.container.textContent).toContain("Earlier finding.");
});

it.each([
  ["failed", "Task failed."],
  ["cancelled", "Cancelled by user"],
  ["timed_out", "Task timed out."],
  ["polling_timed_out", "Polling timeout"],
] as const)(
  "keeps the interruption and the %s detail when the card opens",
  (status, error) => {
    setup(
      false,
      parseSubtaskResult("", {
        subagent_status: status,
        subagent_stop_reason: "model_stream_interrupted",
        subagent_error: error,
        subagent_result_brief: "One receipt matched.",
      }),
    );
    const trigger = screen.getByRole("button", {
      name: /Interrupted/,
      expanded: false,
    });
    expect(screen.getByText("Interrupted").closest(".opacity-67")).toBeNull();
    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByText(enUS.interruptedReply.reason)).toHaveLength(1);
    expect(screen.getAllByText(error)).toHaveLength(1);
    expect(screen.queryAllByText("One receipt matched.")).toHaveLength(
      status === "cancelled" ? 0 : 1,
    );
    expect(screen.queryByText(enUS.subtasks.completed)).toBeNull();
  },
);

it.each([
  undefined,
  "model_stream_interrupted",
  enUS.interruptedReply.reason,
  "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
])("explains an interruption once without a distinct error (%s)", (error) => {
  setup(false, {
    status: "failed",
    stopReason: "model_stream_interrupted",
    error,
  });
  fireEvent.click(screen.getByRole("button"));
  expect(screen.getAllByText(enUS.interruptedReply.reason)).toHaveLength(1);
  expect(
    screen.queryByText(/Its planned actions|model_stream_interrupted/),
  ).toBeNull();
});

it.each([undefined, "One receipt matched."])(
  "shows a saved step once after timeout with brief %s",
  (result) => {
    const notice =
      "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.";
    setup(false, {
      status: "failed",
      stopReason: "model_stream_interrupted",
      error: "Polling timeout",
      result,
      steps: [
        {
          message_index: 1,
          kind: "ai",
          text: "One receipt matched.\n\n" + notice,
        },
      ],
    });
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getAllByText("One receipt matched.")).toHaveLength(1);
    expect(screen.getAllByText("Polling timeout")).toHaveLength(1);
    expect(screen.getAllByText(enUS.interruptedReply.reason)).toHaveLength(1);
    expect(screen.queryByText(notice)).toBeNull();
  },
);

it("leaves out reasoning written inside a result", () => {
  const view = setup(false, {
    status: "completed",
    result: "<think>Count them again.</think>\n\nTwo receipts matched.",
  });
  fireEvent.click(screen.getByRole("button"));
  expect(view.container.textContent).toContain("Two receipts matched.");
  expect(view.container.textContent).not.toContain("Count them again.");
});

it("shows the token count until the reader turns the counts off", () => {
  const used: Partial<Subtask> = {
    status: "completed",
    result: "Done",
    usage: { inputTokens: 700, outputTokens: 50, totalTokens: 750 },
  };
  expect(setup(false, used).container.textContent).toContain("750");
  cleanup();
  updateLocalSettings("tokenUsage", { inlineMode: "off" });
  expect(setup(false, used).container.textContent).not.toMatch(
    new RegExp(`750|${enUS.tokenUsage.label}`),
  );
  updateLocalSettings("tokenUsage", { inlineMode: "per_turn" });
});

it("keeps an ordinary timeout separate from a reply interruption", () => {
  setup(
    false,
    parseSubtaskResult("", {
      subagent_status: "timed_out",
      subagent_error: "Polling timeout",
      subagent_result_brief: "Unconfirmed result",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: /Subtask failed/ }));
  expect(screen.getAllByText("Polling timeout")).toHaveLength(1);
  expect(screen.queryByText(enUS.interruptedReply.reason)).toBeNull();
  expect(screen.queryByText("Unconfirmed result")).toBeNull();
});
