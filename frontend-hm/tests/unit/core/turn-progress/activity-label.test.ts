import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import {
  UPLOAD_PLACEHOLDER_ELEMENT,
  UPLOAD_PLACEHOLDER_ID_PREFIX,
} from "@/core/messages/utils";
import { runActivityLabel, parseTurnProgress } from "@/core/turn-progress";
import type { TurnProgress } from "@/core/turn-progress";

const human = {
  id: "h-1",
  type: "human",
  content: "Make the report",
} as Message;
test("a synth can start after text and only trusted fields select the line", () => {
  const event = {
    type: "synth_start",
    run_id: "reply",
    sequence: 1,
    active: true,
  };
  const progress = parseTurnProgress(event);
  expect(parseTurnProgress(event, "reply")).toEqual(progress);
  expect(parseTurnProgress(event, null)).toBeNull();
  expect(parseTurnProgress({ ...event, active: false }, "later")).toBeNull();
  const props = {
    messages: [human, { type: "ai", content: "Checking." } as Message],
    t: enUS,
    isLoading: true,
    progress,
  };
  expect(runActivityLabel({ ...props, agentName: "Analyst" })).toBe(
    "Analyst is getting ready for the next step…",
  );
  expect(runActivityLabel(props)).toBeNull();
  for (const invalid of [
    { sequence: 0 },
    { sequence: 1.5 },
    { active: "true" },
    { name: "other" },
  ]) {
    expect(parseTurnProgress({ ...event, ...invalid })).toBeNull();
  }
});
const hiddenHuman = {
  id: "h-2",
  type: "human",
  content: "<slash_skill_activation>report</slash_skill_activation>",
  additional_kwargs: { hide_from_ui: true },
} as Message;
const stage = (s: TurnProgress["stage"]): TurnProgress => ({
  runId: "run-1",
  stage: s,
  atMs: 5,
});
const call = (id: string, description?: string) =>
  ({
    id,
    name: "bash",
    args: { command: "python report.py build", description },
  }) as never;

describe("runActivityLabel", () => {
  test("preparation and the next step differ in an ordinary chat", () => {
    const props = { messages: [human], isLoading: true, t: zhCN };
    const progress = stage("workspace_starting");
    expect(runActivityLabel({ ...props, progress: stage("preparing") })).toBe(
      "准备中…",
    );
    expect(runActivityLabel({ ...props, progress })).toBe(
      "正在为下一步做准备…",
    );
    const named = { ...props, progress, agentName: "Workspace" };
    expect(runActivityLabel(named)).toBe("Workspace 正在为下一步做准备…");
    expect(runActivityLabel({ ...named, sandboxStartingLong: true })).toBe(
      "Workspace 仍在准备中。一段时间未使用后，准备工作可能会久一些。",
    );
  });
  test("names the agent's preparation and sandbox start, with a longer-start explanation", () => {
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("preparing"),
        t: enUS,
        agentName: "Researcher",
      }),
    ).toBe("Getting Researcher ready…");
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("workspace_starting"),
        t: enUS,
        agentName: "Researcher",
      }),
    ).toBe("Researcher is getting ready for the next step…");
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("workspace_starting"),
        t: enUS,
        agentName: "Researcher",
        sandboxStartingLong: true,
      }),
    ).toBe(
      "Researcher is still getting ready. This can take longer after a quiet period.",
    );
  });
  test("names the stage while the run has produced nothing the person can see", () => {
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("preparing"),
        t: enUS,
      }),
    ).toBe("Preparing…");
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("workspace_starting"),
        t: enUS,
      }),
    ).toBe("Getting ready for the next step…");
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: stage("thinking"),
        t: enUS,
      }),
    ).toBe("Thinking…");
  });

  test("is Working… (null) before any frame and once the turn is over", () => {
    expect(
      runActivityLabel({
        isLoading: true,
        messages: [human],
        progress: null,
        t: enUS,
      }),
    ).toBeNull();
    expect(
      runActivityLabel({
        isLoading: false,
        messages: [human],
        progress: stage("thinking"),
        t: enUS,
      }),
    ).toBeNull();
  });

  test("steps aside once a tool card is on screen, whether or not it has a description", () => {
    for (const description of ["Build the August report", undefined]) {
      const messages = [
        human,
        {
          id: "ai-1",
          type: "ai",
          content: "",
          tool_calls: [call("c1", description)],
        },
      ] as Message[];
      expect(
        runActivityLabel({
          isLoading: true,
          messages,
          progress: stage("thinking"),
          t: enUS,
        }),
      ).toBeNull();
    }
  });

  test("steps aside once answer text is streaming", () => {
    const messages = [
      human,
      { id: "ai-1", type: "ai", content: "August was" },
    ] as Message[];
    expect(
      runActivityLabel({
        isLoading: true,
        messages,
        progress: stage("thinking"),
        t: enUS,
      }),
    ).toBeNull();
    const blocks = [
      human,
      { id: "ai-1", type: "ai", content: [{ type: "text", text: "August" }] },
    ] as Message[];
    expect(
      runActivityLabel({
        isLoading: true,
        messages: blocks,
        progress: stage("thinking"),
        t: enUS,
      }),
    ).toBeNull();
  });

  test("an empty AI message is not yet output", () => {
    const messages = [
      human,
      { id: "ai-1", type: "ai", content: "" },
    ] as Message[];
    expect(
      runActivityLabel({
        isLoading: true,
        messages,
        progress: stage("thinking"),
        t: enUS,
      }),
    ).toBe("Thinking…");
  });

  test("a slash-command turn's hidden human message still starts the turn", () => {
    // The previous turn ended with an unanswered tool call; this turn's own
    // message is hidden from the list. The old turn's card must not count.
    const messages = [
      human,
      { id: "ai-0", type: "ai", content: "", tool_calls: [call("c0")] },
      hiddenHuman,
    ] as Message[];
    expect(
      runActivityLabel({
        isLoading: true,
        messages,
        progress: stage("preparing"),
        t: enUS,
      }),
    ).toBe("Preparing…");
  });

  test("is not masked by the client's own upload placeholder", () => {
    // An upload turn shows an optimistic AI message ("Uploading files, please
    // wait...") beside the human message until the server's first update
    // replaces the list; a cold sandbox makes that 10 s or more. It is not
    // model output.
    const messages = [
      {
        ...human,
        additional_kwargs: { files: [{ filename: "x.xlsx", size: 1 }] },
      },
      {
        id: `${UPLOAD_PLACEHOLDER_ID_PREFIX}1`,
        type: "ai",
        content: enUS.uploads.uploadingFiles,
        additional_kwargs: { element: UPLOAD_PLACEHOLDER_ELEMENT },
      },
    ] as Message[];
    expect(
      runActivityLabel({
        isLoading: true,
        messages,
        progress: stage("workspace_starting"),
        t: enUS,
      }),
    ).toBe("Getting ready for the next step…");
  });
});
