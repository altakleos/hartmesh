import type { AIMessage, Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { reportTurns } from "@/core/artifact-views/report-presentation";
import { loadArtifactContentFromToolCall } from "@/core/artifacts/loader";
import { buildWriteFileDraftContent } from "@/core/artifacts/preview";
import { buildWriteFileArtifactURL } from "@/core/artifacts/utils";
import { enUS } from "@/core/i18n/locales/en-US";
import { getArtifactArchiveCandidatesByGroupIndex } from "@/core/messages/artifact-archive";
import { unsentAnswerMessages } from "@/core/messages/service-question";
import {
  getToolCalls,
  hasUnclearResult,
  repeatedToolCallIds,
} from "@/core/messages/tool-calls";
import { runningToolStepHeading } from "@/core/messages/tool-step";
import { buildTokenDebugSteps } from "@/core/messages/usage-model";
import {
  extractPresentFilesFromMessage,
  getBranchableAssistantGroupIds,
  getLatestEditableTurn,
  getMessageGroups,
  hasFinalAgentAnswer,
  hasPresentFiles,
  hasSubagent,
  hasToolCalls,
} from "@/core/messages/utils";
import { messageToStep } from "@/core/tasks/steps";
import { explainLastToolCall } from "@/core/tools/utils";
import { runActivityLabel } from "@/core/turn-progress/activity-label";

const args = {
  command: 'echo "hello"',
  description: "执行压缩",
  nested: { keep: true },
};
const call = { id: "call-1", name: "bash", type: "tool_call" as const, args };
const report = "/mnt/user-data/outputs/report.md";
const human: Message = { id: "user", type: "human", content: "Read it" };

function assistant(tool_calls: unknown, extra: Record<string, unknown> = {}) {
  return {
    type: "ai",
    id: "owner",
    content: "",
    tool_calls,
    ...extra,
  } as unknown as AIMessage;
}

function serialized(...calls: unknown[]) {
  return JSON.stringify(calls);
}

function result(id: string, extra: Record<string, unknown> = {}) {
  return {
    type: "tool",
    id: `result-${id}`,
    tool_call_id: id,
    content: "OK",
    ...extra,
  } as unknown as Message;
}

describe("getToolCalls", () => {
  test("preserves the original SDK array and extra fields on valid calls", () => {
    const calls = [{ ...call, index: 0 }];
    expect(getToolCalls(assistant(calls))).toBe(calls);
  });

  test.each(["array", "string", "string args", "both strings"])(
    "accepts %s without mutating the source",
    (shape) => {
      const calls = [
        {
          ...call,
          args: /args|both/.test(shape) ? JSON.stringify(args) : args,
        },
      ];
      const message = assistant(
        /^(string|both strings)$/.test(shape) ? JSON.stringify(calls) : calls,
      );
      const before = JSON.stringify(message);
      expect(getToolCalls(message)).toEqual([call]);
      expect(JSON.stringify(message)).toBe(before);
    },
  );

  test.each([
    undefined,
    null,
    false,
    1,
    {},
    "",
    "not JSON",
    '[{"name":"bash"',
    '"text"',
    "null",
    "{}",
  ])("ignores a non-list or malformed tool_calls value: %j", (tool_calls) =>
    expect(getToolCalls(assistant(tool_calls))).toEqual([]),
  );

  test.each(["human", "tool", "system", undefined])(
    "ignores tool calls on a %s message",
    (type) => expect(getToolCalls({ type, tool_calls: [call] })).toEqual([]),
  );

  test("filters malformed entries while retaining calls without optional IDs", () => {
    expect(
      getToolCalls(
        assistant([
          null,
          42,
          "x",
          [],
          {},
          { name: 42 },
          { name: " " },
          { ...call, id: {} },
          call,
          { name: "bash", args },
        ]),
      ),
    ).toEqual([call, { name: "bash", args }]);
  });

  test.each([
    undefined,
    null,
    [],
    false,
    42,
    "not JSON",
    "null",
    "[]",
    '"command"',
    '{"command":"echo "hello""}',
  ])("keeps the call when its args are unavailable: %j", (unreadable) => {
    expect(getToolCalls(assistant([{ ...call, args: unreadable }]))).toEqual([
      { ...call, args: {} },
    ]);
  });
});

describe("a turn that ends in tool calls", () => {
  test.each([
    { tool_calls: [{ id: "read-call" }], complete: false },
    { tool_calls: "invalid JSON", complete: false },
    { tool_calls: serialized(call), complete: false },
    { tool_calls: "[]", complete: true },
    { tool_calls: [], complete: true },
    { tool_calls: null, complete: true },
    { tool_calls: undefined, complete: true },
  ])("gates Branch and Edit for $tool_calls", ({ tool_calls, complete }) => {
    const reply = assistant(tool_calls, {
      id: "reply",
      content: "Reading the file",
    });
    const groups = getMessageGroups([human, reply]);
    expect(hasToolCalls(reply)).toBe(!complete);
    expect(hasFinalAgentAnswer([human, reply])).toBe(complete);
    expect(getBranchableAssistantGroupIds(groups, false).has("reply")).toBe(
      complete,
    );
    expect(getLatestEditableTurn(groups, false)?.humanMessage).toBe(
      complete ? human : undefined,
    );
  });
});

describe("a decoded call is not evidence of a delivered file", () => {
  const present = {
    id: "call-1",
    name: "present_files",
    args: { filepaths: [report] },
  };
  const receipt = result("call-1", {
    name: "present_files",
    content: "Successfully presented files",
    additional_kwargs: { presented_files: [report] },
  });
  const shapes = [
    ["a serialized list", serialized(present)],
    [
      "serialized arguments",
      [{ ...present, args: JSON.stringify(present.args) }],
    ],
  ] as const;

  test.each(shapes)("unanswered, from %s, it offers no file", (_, value) => {
    const message = assistant(value, { run_id: "run-1" });
    const groups = getMessageGroups([human, message]);
    expect(groups.map((group) => group.type)).toEqual([
      "human",
      "assistant:processing",
    ]);
    expect(hasPresentFiles(message)).toBe(false);
    expect(extractPresentFilesFromMessage(message, [message])).toEqual([]);
    expect(getArtifactArchiveCandidatesByGroupIndex(groups)).toEqual([
      undefined,
      undefined,
    ]);
    expect(
      reportTurns(
        getMessageGroups([
          human,
          assistant(
            serialized({ ...present, args: { filepaths: ["a.view.json"] } }),
          ),
        ]),
      ).turns,
    ).toEqual([]);
  });

  test.each(shapes)(
    "answered by the server, from %s, it offers the receipt's files",
    (_, value) => {
      const message = assistant(value, {
        run_id: "run-1",
        content: "Here are the files.",
      });
      const groups = getMessageGroups([human, message, receipt]);
      expect(groups.map((group) => group.type)).toEqual([
        "human",
        "assistant:present-files",
      ]);
      expect(
        extractPresentFilesFromMessage(message, groups[1]!.messages),
      ).toEqual([report]);
      expect(getArtifactArchiveCandidatesByGroupIndex(groups)[1]).toEqual({
        runId: "run-1",
      });
    },
  );

  test.each([
    ["an error", { status: "error", content: "denied" }],
    ["a text error", { content: "Error: outside the outputs folder" }],
    ["a result without the server's record", { content: "Presented" }],
    [
      "a malformed record",
      { content: "OK", additional_kwargs: { presented_files: report } },
    ],
  ])("%s offers no file", (_, extra) => {
    const message = assistant(serialized(present));
    const answer = result("call-1", extra);
    expect(hasPresentFiles(message, [answer])).toBe(false);
    expect(extractPresentFilesFromMessage(message, [answer])).toEqual([]);
  });

  test("lists what the server recorded, not what the call asked for", () => {
    const message = assistant(
      serialized({
        ...present,
        args: { filepaths: [report, "/mnt/user-data/outputs/planned.md"] },
      }),
    );
    expect(extractPresentFilesFromMessage(message, [receipt])).toEqual([
      report,
    ]);
  });

  test("an SDK call in the same list keeps its own rule", () => {
    const message = assistant([
      { ...present, id: "sdk" },
      {
        ...present,
        id: "text",
        args: JSON.stringify({ filepaths: ["planned.md"] }),
      },
    ]);
    expect(extractPresentFilesFromMessage(message)).toEqual([report]);
  });
});

describe("a cut stream's unconfirmed calls stay unread", () => {
  const cuts = [
    { response_metadata: { stream_truncated: true } },
    { response_metadata: { stream_terminal_invalidated: true } },
    {
      additional_kwargs: {
        model_length_termination: { detector: "stream_truncated_tool_call" },
      },
    },
  ];
  const calls = [
    call,
    { id: "files", name: "present_files", args: { filepaths: [report] } },
    { id: "task", name: "task", args: { prompt: "Check the totals" } },
  ];

  test.each(cuts)("a serialized list is not decoded for %j", (cut) => {
    const message = assistant(JSON.stringify(calls), {
      ...cut,
      content: "Partial answer",
    });
    expect(getToolCalls(message)).toEqual([]);
    expect(hasSubagent(message)).toBe(false);
    expect(hasPresentFiles(message)).toBe(false);
    expect(extractPresentFilesFromMessage(message)).toEqual([]);
    // The list is still there, so the partial text is not a finished answer.
    expect(hasToolCalls(message)).toBe(true);
    expect(hasFinalAgentAnswer([human, message])).toBe(false);
  });

  test.each(cuts)("serialized arguments are not decoded for %j", (cut) => {
    const message = assistant([{ ...call, args: JSON.stringify(args) }], cut);
    expect(getToolCalls(message)).toEqual([{ ...call, args: {} }]);
  });
});

describe("repeated call IDs", () => {
  test("count calls that no step can show", () => {
    const messages = [
      assistant([call]),
      assistant(serialized({ id: call.id }), { id: "other" }),
      assistant(serialized({ ...call, id: "call-2" }), { id: "third" }),
    ];
    expect(getToolCalls(messages[1]!)).toEqual([]);
    expect(repeatedToolCallIds(messages)).toEqual(new Set(["call-1"]));
  });

  test("leave a decoded call's result unclaimed, and an SDK call as it was", () => {
    const decoded = assistant(serialized(call));
    const sdk = assistant([call], { id: "sdk" });
    const repeated = repeatedToolCallIds([decoded, sdk]);
    expect(hasUnclearResult(decoded, getToolCalls(decoded)[0]!, repeated)).toBe(
      true,
    );
    expect(hasUnclearResult(sdk, getToolCalls(sdk)[0]!, repeated)).toBe(false);
    expect(
      hasUnclearResult(decoded, getToolCalls(decoded)[0]!, new Set()),
    ).toBe(false);
  });
});

describe("drafts of files a serialized call wrote", () => {
  const write = (id: string, content: string, append = false) => ({
    id,
    name: "write_file",
    args: { path: report, content, append },
  });
  const url = buildWriteFileArtifactURL({
    filepath: report,
    messageId: "second",
    toolCallId: "w2",
  });

  test("are read from the call's own input", () => {
    const messages = [
      assistant(serialized(write("w1", "one ")), { id: "first" }),
      result("w1"),
      assistant(serialized(write("w2", "two", true)), { id: "second" }),
      result("w2"),
    ];
    expect(buildWriteFileDraftContent({ filepath: url, messages })).toBe(
      "one two",
    );
    expect(
      loadArtifactContentFromToolCall({ url, thread: { messages } as never }),
    ).toBe("one two");
  });

  test("leave out an earlier write whose result could be another call's", () => {
    const messages = [
      assistant(serialized(write("same", "one ")), { id: "first" }),
      result("same"),
      assistant(serialized({ id: "same" }), { id: "unnamed" }),
      assistant(serialized(write("w2", "two", true)), { id: "second" }),
      result("w2"),
    ];
    expect(buildWriteFileDraftContent({ filepath: url, messages })).toBe("two");
  });
});

describe("the other readers of a serialized list", () => {
  test("hide an unsent service answer only when every call is its own", () => {
    const attempt = result("ask", {
      artifact: { service_question_attempt: true },
    });
    const only = assistant(serialized({ id: "ask", name: "mail_send" }));
    const mixed = assistant(
      serialized({ id: "ask", name: "mail_send" }, { name: "bash" }),
    );
    expect(unsentAnswerMessages([only, attempt]).has(only)).toBe(true);
    expect(unsentAnswerMessages([mixed, attempt]).has(mixed)).toBe(false);
    expect(unsentAnswerMessages([assistant("[]"), attempt]).size).toBe(1);
  });

  test("name the running step, the token step and the subtask step", () => {
    const message = assistant(serialized(call), {
      usage_metadata: { input_tokens: 1, output_tokens: 2, total_tokens: 3 },
    });
    expect(runningToolStepHeading([human, message], enUS.toolCalls)).toBe(
      args.description,
    );
    expect(buildTokenDebugSteps([message], enUS)[0]?.label).toBe(
      args.description,
    );
    expect(explainLastToolCall(message, enUS)).toBe(args.description);
    expect(messageToStep(message as never, 0).tool_calls).toEqual([
      { name: "bash", args },
    ]);
  });

  test("fall back to thinking when no call can be read", () => {
    for (const value of ["not JSON", [{ id: "nameless" }]]) {
      expect(explainLastToolCall(assistant(value), enUS)).toBe(
        enUS.common.thinking,
      );
      expect(messageToStep(assistant(value) as never, 0).tool_calls).toEqual(
        [],
      );
    }
  });

  test("keep the stage label until a step is really on screen", () => {
    const label = (tool_calls: unknown) =>
      runActivityLabel({
        isLoading: true,
        messages: [human, assistant(tool_calls)],
        progress: { stage: "thinking" } as never,
        t: enUS,
      });
    expect(label(serialized(call))).toBeNull();
    expect(label("[]")).toBe(enUS.runProgress.thinking);
  });
});
