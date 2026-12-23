import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, it } from "@rstest/core";

import {
  sharedSubtaskDispatches,
  subtaskDispatchKey,
  subtaskDispatchRuns,
  taskEventToSubtaskUpdate,
} from "@/core/tasks/lifecycle";

describe("taskEventToSubtaskUpdate", () => {
  it("maps a task-start event to the effective model for that task", () => {
    expect(
      taskEventToSubtaskUpdate({
        type: "task_started",
        task_id: "call-1",
        description: "Research auth",
        model_name: "claude-3-7-sonnet",
      }),
    ).toEqual({
      id: "call-1",
      modelName: "claude-3-7-sonnet",
    });
  });

  it("maps a running event to its cumulative token snapshot", () => {
    expect(
      taskEventToSubtaskUpdate({
        type: "task_running",
        task_id: "call-1",
        model_name: "claude-3-7-sonnet",
        usage: {
          input_tokens: 100,
          output_tokens: 20,
          total_tokens: 120,
        },
      }),
    ).toEqual({
      id: "call-1",
      modelName: "claude-3-7-sonnet",
      usage: {
        inputTokens: 100,
        outputTokens: 20,
        totalTokens: 120,
      },
    });
  });
});

describe("subtask dispatches", () => {
  const human = (id: string, additional_kwargs = {}) =>
    ({ type: "human", id, content: id, additional_kwargs }) as Message;
  const dispatch = (id: string, run_id?: string, calls = ["check"]) =>
    ({
      type: "ai",
      id,
      content: "",
      ...(run_id ? { run_id } : {}),
      tool_calls: calls.map((call) => ({ name: "task", id: call, args: {} })),
    }) as unknown as Message;
  const steer = human("steer", { run_input_id: "input", run_id: "r1" });

  it("reads dispatches saved as text like those saved as a list", () => {
    const saved = [
      dispatch("a", "r1"),
      dispatch("b", "r1"),
      dispatch("c", "r1", ["other"]),
    ].map((message) => ({
      ...message,
      tool_calls: JSON.stringify(
        (message as { tool_calls: object }).tool_calls,
      ),
    })) as unknown as Message[];
    const messages = [human("h1"), ...saved];
    const runs = subtaskDispatchRuns(messages);
    expect([...runs]).toEqual([
      ["c", "r1"],
      ["b", "r1"],
      ["a", "r1"],
    ]);
    expect([...sharedSubtaskDispatches(messages, runs)]).toEqual([
      subtaskDispatchKey("a", "check"),
      subtaskDispatchKey("b", "check"),
    ]);
  });

  it.each<[string, Message[], string | undefined, string[]]>([
    [
      "one run, across an instruction sent into it",
      [human("h1"), dispatch("a", "r1"), steer, dispatch("b", "r1")],
      undefined,
      ["a", "b"],
    ],
    [
      "one run, before either message names it",
      [human("h1"), dispatch("a"), steer, dispatch("b")],
      undefined,
      ["a", "b"],
    ],
    [
      "one run, when only the older message names it",
      [human("h1"), dispatch("a", "r1"), dispatch("b")],
      "r1",
      ["a", "b"],
    ],
    [
      "the same call twice in one message",
      [human("h1"), dispatch("a", "r1", ["check", "check"])],
      undefined,
      ["a"],
    ],
    [
      "separate runs",
      [human("h1"), dispatch("a", "r1"), human("h2"), dispatch("b", "r2")],
      undefined,
      [],
    ],
    [
      "separate runs, the current one not named yet",
      [human("h1"), dispatch("a", "r1"), human("h2"), dispatch("b")],
      undefined,
      [],
    ],
    [
      "separate runs under one visible message",
      [human("h1"), dispatch("a", "r1"), dispatch("b")],
      "r2",
      [],
    ],
    [
      "different calls in one run",
      [human("h1"), dispatch("a", "r1"), dispatch("b", "r1", ["other"])],
      undefined,
      [],
    ],
  ])("finds them in %s", (_, messages, liveRunId, expected) => {
    const runs = subtaskDispatchRuns(messages, liveRunId);
    expect([...sharedSubtaskDispatches(messages, runs)]).toEqual(
      expected.map((id) => subtaskDispatchKey(id, "check")),
    );
  });

  it("gives the live run only the unnamed dispatches of its own turn", () => {
    const messages = [
      human("h1"),
      dispatch("old"),
      human("h2"),
      dispatch("a"),
      steer,
      dispatch("b"),
      dispatch("named", "r0"),
    ];
    const streamed = subtaskDispatchRuns(messages, "r1");
    expect(Object.fromEntries(streamed)).toEqual({
      a: "r1",
      b: "r1",
      named: "r0",
    });
    // Another run in the same turn takes over none of them.
    const next = [...messages, dispatch("c")];
    expect(
      Object.fromEntries(subtaskDispatchRuns(next, "r2", streamed)),
    ).toEqual({ a: "r1", b: "r1", named: "r0", c: "r2" });
    // Once history names the run, that is the answer.
    expect(
      subtaskDispatchRuns([dispatch("a", "saved")], "r2", streamed).get("a"),
    ).toBe("saved");
  });
});
