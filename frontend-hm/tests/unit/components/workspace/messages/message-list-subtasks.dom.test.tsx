import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import type { ReactNode } from "react";

import { MessageList } from "@/components/workspace/messages/message-list";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import type { MessageGroup } from "@/core/messages/utils";
import { fetchSubtaskSteps } from "@/core/tasks/api";
import { SubtasksProvider, useUpdateSubtask } from "@/core/tasks/context";
import { liveSubtaskKey } from "@/core/tasks/lifecycle";
import type { SubtaskStep } from "@/core/tasks/steps";

import { FlipDisplay as StaticFlipDisplay } from "../../../helpers/flip-display";

rs.mock("@/core/tasks/api", () => ({ fetchSubtaskSteps: rs.fn() }));
rs.mock("@/components/workspace/flip-display", () => ({
  FlipDisplay: (props: Parameters<typeof StaticFlipDisplay>[0]) => (
    <StaticFlipDisplay {...props} />
  ),
}));
rs.mock("@/core/artifact-views/report-presentation", () => ({
  reportTurns: () => ({ byGroup: new Map(), turns: [] }),
  useReportDocuments: () => ({ documents: [], pendingPaths: new Set() }),
}));
rs.mock("@/components/ai-elements/conversation", () => ({
  useConversationScroll: () => undefined,
  ConversationScrollButton: () => null,
  Conversation: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
  ConversationContent: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
}));
rs.mock("@/components/workspace/messages/virtual-message-list", () => ({
  VirtualMessageList: ({
    groups,
    renderGroup,
  }: {
    groups: MessageGroup[];
    renderGroup: (group: MessageGroup, index: number) => ReactNode;
  }) => (
    <div>
      {groups.map((group, index) => (
        <div key={`${group.type}:${group.id}`}>{renderGroup(group, index)}</div>
      ))}
    </div>
  ),
}));
// A list that writes task state on every render would hang the test.
const renders = rs.hoisted(() => ({ count: 0 }));
rs.mock("@/components/workspace/messages/message-list-item", () => ({
  MessageListItem: () => {
    if (++renders.count > 200) throw new Error("The list never settled");
    return null;
  },
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useWorkspacePresentation: () => ({ technicalScreens: true }),
}));

afterEach(() => {
  cleanup();
  rs.clearAllMocks();
  renders.count = 0;
});

const human = (id: string, extra: object = {}) =>
  ({ type: "human", id, content: id, ...extra }) as Message;

const dispatch = (
  id: string,
  prompt: string,
  run_id?: string,
  call = "check",
) =>
  ({
    type: "ai",
    id,
    content: "",
    ...(run_id ? { run_id } : {}),
    tool_calls: [{ name: "task", id: call, args: { prompt } }],
  }) as unknown as Message;

const result = (
  id: string,
  text: string,
  tokens: number,
  { interrupted = false, run_id }: { interrupted?: boolean; run_id?: string },
) =>
  ({
    type: "tool",
    id,
    name: "task",
    tool_call_id: "check",
    content: interrupted ? "Task failed." : `Task Succeeded. Result: ${text}`,
    ...(run_id ? { run_id } : {}),
    additional_kwargs: {
      subagent_status: interrupted ? "failed" : "completed",
      ...(interrupted
        ? { subagent_stop_reason: "model_stream_interrupted" }
        : {}),
      subagent_result_brief: text,
      subagent_token_usage: {
        input_tokens: tokens - 5,
        output_tokens: 5,
        total_tokens: tokens,
      },
    },
  }) as unknown as Message;

const receipt = (id: string) =>
  ({
    type: "tool",
    id,
    name: "task",
    tool_call_id: "check",
    content: "Pending",
    additional_kwargs: { subagent_pending: true, run_id: "run-1" },
  }) as unknown as Message;

const step = (tool_name: string, message_index = 1): SubtaskStep => ({
  kind: "tool",
  text: "",
  tool_name,
  message_index,
});

const usage = (totalTokens: number) => ({
  inputTokens: totalTokens - 5,
  outputTokens: 5,
  totalTokens,
});

function setup() {
  let update!: ReturnType<typeof useUpdateSubtask>;
  function Stream() {
    update = useUpdateSubtask();
    return null;
  }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(["models"], {
    models: [],
    token_usage: { enabled: true },
  });
  const tree = (messages: Message[], live?: string) => (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <SubtasksProvider>
          <Stream />
          <MessageList
            threadId="thread-1"
            activeRunId={live}
            thread={
              {
                messages,
                isLoading: live !== undefined,
                isThreadLoading: false,
                values: {},
                getMessagesMetadata: () => undefined,
              } as unknown as React.ComponentProps<typeof MessageList>["thread"]
            }
          />
        </SubtasksProvider>
      </I18nContext.Provider>
    </QueryClientProvider>
  );
  const view = render(tree([]));
  return {
    show: (messages: Message[], live?: string) =>
      view.rerender(tree(messages, live)),
    stream: (runId: string, text: string, tokens: number, index = 1) =>
      act(async () =>
        update({
          id: liveSubtaskKey(runId, "check"),
          modelName: "live-model",
          usage: usage(tokens),
          steps: [step(text, index)],
        }),
      ),
  };
}

const header = (prompt: string) =>
  screen.getByRole("button", { name: new RegExp(prompt) });
const card = (prompt: string) =>
  header(prompt).closest('[data-theme-part="card"]')!.textContent;

describe("a call id reused within one run", () => {
  // Saved rows name the run. A live frame can leave it out.
  it.each([
    ["saved", "run-1"],
    ["live", undefined],
  ])("keeps each task's own evidence (%s messages)", async (_, run_id) => {
    const { show, stream } = setup();
    const first = [
      human("start"),
      dispatch("one", "Check receipts", run_id),
      result("one-result", "One receipt matched.", 20, {
        interrupted: true,
        run_id,
      }),
    ];
    const both = [...first, dispatch("two", "Check budget", run_id)];
    show(both, "run-1");
    await stream("run-1", "Budget step", 50);

    expect(card("Check receipts")).toContain("20 Tokens");
    expect(card("Check receipts")).not.toContain("50 Tokens");
    // Nothing says which task the live numbers belong to, and a label that
    // waits for them would never resolve.
    expect(card("Check budget")).toContain(enUS.subtasks.in_progress);
    expect(card("Check budget")).not.toContain("Tokens");
    expect(card("Check budget")).not.toContain("live-model");
    expect(card("Check budget")).not.toContain(enUS.tokenUsage.collecting);

    fireEvent.click(header("Check receipts"));
    fireEvent.click(header("Check budget"));
    expect(card("Check receipts")).toContain("One receipt matched.");
    expect(document.body.textContent).not.toContain("Budget step");

    const settled = [
      ...both,
      result("two-result", "Budget checked.", 50, { run_id }),
    ];
    for (const live of ["run-1", undefined]) {
      show(settled, live);
      expect(card("Check receipts")).toContain("One receipt matched.");
      expect(card("Check receipts")).not.toContain("Budget checked.");
      expect(card("Check budget")).toContain("Budget checked.");
      expect(document.body.textContent).not.toContain("Budget step");
    }
    fireEvent.click(header("Check receipts"));
    fireEvent.click(header("Check budget"));
    expect(card("Check receipts")).toContain("20 Tokens");
    expect(card("Check budget")).toContain("50 Tokens");
    // The step history cannot tell the two apart either.
    expect(fetchSubtaskSteps).not.toHaveBeenCalled();
  });

  it("drops a step history that arrives after the second dispatch", async () => {
    let finish!: (steps: SubtaskStep[]) => void;
    rs.mocked(fetchSubtaskSteps).mockImplementation(
      () => new Promise((resolve) => (finish = resolve)),
    );
    const { show } = setup();
    const first = [
      human("start"),
      dispatch("one", "Check receipts", "run-1"),
      result("one-result", "One receipt matched.", 20, {
        interrupted: true,
        run_id: "run-1",
      }),
    ];
    show(first, "run-1");
    fireEvent.click(header("Check receipts"));
    expect(fetchSubtaskSteps).toHaveBeenCalledTimes(1);

    show([...first, dispatch("two", "Check budget", "run-1")], "run-1");
    await act(async () => finish([step("Budget step")]));

    expect(card("Check receipts")).toContain("One receipt matched.");
    expect(document.body.textContent).not.toContain("Budget step");
  });
});

// The other dispatch can be on a history page that is not loaded. Its result
// then arrives without it and is grouped with the dispatch that is shown.
describe("a second result under one dispatch", () => {
  const steer = human("steer", { additional_kwargs: { run_input_id: "x" } });
  const budget = dispatch("two", "Check budget", "run-1");
  const other = result("one-result", "Receipts checked.", 70, {
    run_id: "run-1",
  });

  it("settles on one of them", () => {
    const { show } = setup();
    const own = result("two-result", "Budget checked.", 50, {
      run_id: "run-1",
    });
    show([steer, budget, other, own]);
    fireEvent.click(header("Check budget"));
    expect(card("Check budget")).toContain("Budget checked.");
    expect(card("Check budget")).not.toContain("Receipts checked.");
  });

  it("does not finish a task whose own receipt is still pending", () => {
    const { show } = setup();
    show([steer, budget, other, receipt("two-result")], "run-1");
    expect(card("Check budget")).toContain(enUS.subtasks.in_progress);
    expect(card("Check budget")).not.toContain("70 Tokens");
    fireEvent.click(header("Check budget"));
    expect(card("Check budget")).not.toContain("Receipts checked.");
  });
});

it("keeps a call id reused by separate runs independent", async () => {
  rs.mocked(fetchSubtaskSteps).mockImplementation(async (_thread, runId) => [
    step(runId === "run-1" ? "Receipt step" : "Saved budget step"),
  ]);
  const { show, stream } = setup();
  const messages = [
    human("start"),
    dispatch("one", "Check receipts", "run-1"),
    result("one-result", "Receipts checked.", 20, { run_id: "run-1" }),
    human("next"),
    // The current run's dispatch has not been read back from history yet.
    dispatch("two", "Check budget"),
  ];
  show(messages, "run-2");
  await stream("run-2", "Budget step", 50);

  expect(card("Check receipts")).toContain("20 Tokens");
  expect(card("Check budget")).toContain("50 Tokens");
  expect(card("Check budget")).toContain("live-model");
  await act(async () => fireEvent.click(header("Check receipts")));
  fireEvent.click(header("Check budget"));
  expect(fetchSubtaskSteps).toHaveBeenCalledTimes(1);
  expect(card("Check receipts")).toContain("Receipt step");
  expect(card("Check receipts")).not.toContain("Budget step");
  expect(card("Check budget")).toContain("Budget step");

  // The stream has ended and history has not caught up.
  show(messages);
  expect(card("Check receipts")).toContain("Receipt step");
});

describe("a streamed card while its reply goes on in a later group", () => {
  const start = human("start");
  const receipts = dispatch("one", "Check receipts");
  const done = result("one-result", "Receipts checked.", 20, {});
  const answer = { type: "ai", id: "answer", content: "All good." } as Message;
  const steer = human("steer", {
    additional_kwargs: { run_input_id: "input-1", run_id: "run-1" },
  });

  it.each<[string, Message[]]>([
    ["the answer", [answer]],
    ["another subtask", [dispatch("two", "Check budget", undefined, "c2")]],
    ["an instruction and the answer to it", [steer, answer]],
  ])("keeps its steps when %s follows", async (_, later) => {
    const { show, stream } = setup();
    show([start, receipts], "run-1");
    await stream("run-1", "Receipt step", 12);
    fireEvent.click(header("Check receipts"));
    expect(card("Check receipts")).toContain("Receipt step");

    const all = [start, receipts, done, ...later];
    show(all, "run-1");
    expect(card("Check receipts")).toContain("Receipt step");
    // The stream has ended and history has not named the run yet.
    show(all);
    expect(card("Check receipts")).toContain("Receipt step");
    // The next message starts another run before history arrives.
    show([...all, human("next")], "run-2");
    expect(card("Check receipts")).toContain("Receipt step");
  });

  it("withholds shared steps as soon as a later group reuses the call id", async () => {
    const { show, stream } = setup();
    show([start, receipts], "run-1");
    await stream("run-1", "Receipt step", 12);
    fireEvent.click(header("Check receipts"));
    const both = [start, receipts, done, dispatch("two", "Check budget")];
    for (const live of ["run-1", undefined]) {
      show([...both, answer], live);
      expect(card("Check receipts")).toContain("Receipts checked.");
      expect(document.body.textContent).not.toContain("Receipt step");
    }
  });

  it("leaves an older card without a run alone when a new run reuses its call id", async () => {
    const { show, stream } = setup();
    const older = [start, receipts, done, human("next")];
    show(older, "run-2");
    await stream("run-2", "Budget step", 50);
    show([...older, dispatch("two", "Check budget"), answer], "run-2");
    expect(card("Check receipts")).toContain("20 Tokens");
    expect(card("Check budget")).toContain("50 Tokens");
    fireEvent.click(header("Check receipts"));
    fireEvent.click(header("Check budget"));
    expect(card("Check receipts")).not.toContain("Budget step");
    expect(card("Check budget")).toContain("Budget step");
  });
});

it("keeps one dispatch's live details from its receipt to its result", async () => {
  const { show, stream } = setup();
  const working = [
    human("start"),
    dispatch("one", "Check receipts"),
    receipt("one-result"),
  ];
  const steered = [
    ...working,
    human("steer", {
      additional_kwargs: { run_input_id: "input-1", run_id: "run-1" },
    }),
  ];
  show([human("start"), dispatch("one", "Check receipts")], "run-1");
  expect(card("Check receipts")).toContain(enUS.tokenUsage.collecting);
  await stream("run-1", "Receipt step", 12);
  expect(card("Check receipts")).toContain("12 Tokens");
  show(steered, "run-1");
  expect(card("Check receipts")).toContain("12 Tokens");
  fireEvent.click(header("Check receipts"));
  expect(card("Check receipts")).toContain("Receipt step");

  await stream("run-1", "Second step", 18, 2);
  show(
    [
      human("start"),
      dispatch("one", "Check receipts", "run-1"),
      result("one-result", "Receipts checked.", 20, { run_id: "run-1" }),
      steered[3]!,
    ],
    "run-1",
  );
  expect(card("Check receipts")).toContain("Receipt step");
  expect(card("Check receipts")).toContain("Second step");
  expect(card("Check receipts")).toContain("Receipts checked.");
  fireEvent.click(header("Check receipts"));
  expect(card("Check receipts")).toContain("20 Tokens");
  expect(card("Check receipts")).toContain("live-model");
  expect(fetchSubtaskSteps).not.toHaveBeenCalled();
});
