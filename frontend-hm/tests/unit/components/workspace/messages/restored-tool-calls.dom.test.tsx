import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen, within } from "@testing-library/react";

import { MessageGroup } from "@/components/workspace/messages/message-group";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { getMessageGroups } from "@/core/messages/utils";
import {
  buildVisibleHistoryMessages,
  flattenThreadHistoryPages,
  parseThreadMessagesPageResponse,
} from "@/core/threads/hooks";

import { FlipDisplay as StaticFlipDisplay } from "../../../helpers/flip-display";

rs.mock("@/components/workspace/artifacts", () => ({
  useArtifacts: () => ({
    artifacts: [],
    selectedArtifact: null,
    autoSelect: false,
    autoOpen: false,
    open: false,
    select: () => undefined,
    setOpen: () => undefined,
  }),
}));
rs.mock("@/components/workspace/flip-display", () => ({
  FlipDisplay: (props: Parameters<typeof StaticFlipDisplay>[0]) => (
    <StaticFlipDisplay {...props} />
  ),
}));

afterEach(cleanup);

/** The page's own path for a reload: the feed's rows, then the visible history. */
function restore(...content: Record<string, unknown>[]) {
  const page = parseThreadMessagesPageResponse(
    JSON.parse(
      JSON.stringify({
        data: content.map((message, index) => ({
          run_id: "run-1",
          seq: index + 1,
          content: message,
        })),
        has_more: false,
        next_before_seq: null,
      }),
    ),
  );
  return getMessageGroups(
    buildVisibleHistoryMessages(flattenThreadHistoryPages([page]), new Set()),
  );
}

function show(messages: Message[], replySteps = true) {
  return render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <MessageGroup messages={messages} replySteps={replySteps} />
    </I18nContext.Provider>,
  );
}

function encode(shape: string, ...calls: { args: unknown }[]) {
  const encoded = calls.map((call) => ({
    ...call,
    args: shape === "string args" ? JSON.stringify(call.args) : call.args,
  }));
  return shape === "string" ? JSON.stringify(encoded) : encoded;
}

const bash = {
  id: "call-1",
  name: "bash",
  args: { description: "执行压缩(先备份assets...)", command: "echo hello" },
};
const write = {
  id: "call-1",
  name: "write_file",
  args: { path: "/mnt/user-data/outputs/report.md", content: "# Report" },
};
const answer = (extra: Record<string, unknown> = {}) => ({
  type: "tool",
  id: "result-1",
  tool_call_id: "call-1",
  content: "OK",
  ...extra,
});

describe.each(["array", "string", "string args"])(
  "a saved turn with %s tool calls",
  (shape) => {
    it.each([true, false])(
      "shows one step with its own words (reply steps: %s)",
      (replySteps) => {
        const groups = restore(
          {
            type: "ai",
            id: "ai-1",
            content: "Preparing the archive.",
            tool_calls: encode(shape, bash),
          },
          answer({ name: "bash", content: "archive ready" }),
        );
        expect(groups.map((group) => group.type)).toEqual([
          "assistant:processing",
        ]);
        const view = show(groups[0]!.messages, replySteps);
        expect(screen.getByText("Preparing the archive.")).toBeTruthy();
        expect(
          screen.getAllByText(bash.args.description).length,
        ).toBeGreaterThan(0);
        expect(view.container.textContent).toContain(bash.args.command);
        expect(screen.queryByText(/more steps?/)).toBeNull();
        if (replySteps) {
          expect(screen.getByRole("button", { name: /^1 step/ })).toBeTruthy();
          expect(view.container.querySelectorAll("details")).toHaveLength(1);
        }
      },
    );

    it("says a step did not finish when its own result failed", () => {
      const groups = restore(
        {
          type: "ai",
          id: "ai-1",
          content: "",
          tool_calls: encode(shape, bash),
        },
        answer({ status: "error", content: "exit 1" }),
      );
      show(groups[0]!.messages);
      expect(
        screen.getByText(`Did not finish: ${bash.args.description}`),
      ).toBeTruthy();
    });

    it("counts a made file once its write is confirmed", () => {
      const groups = restore(
        {
          type: "ai",
          id: "ai-1",
          content: "",
          tool_calls: encode(shape, write),
        },
        answer(),
      );
      show(groups[0]!.messages);
      expect(screen.getByRole("button", { name: /^Made 1 file/ })).toBeTruthy();
    });
  },
);

describe("a decoded call claims nothing its result does not", () => {
  it.each([
    ["has no result", []],
    ["has a failed result", [answer({ status: "error", content: "denied" })]],
  ])("a write that %s is a step, not a made file", (_, results) => {
    for (const shape of ["string", "string args"]) {
      const groups = restore(
        {
          type: "ai",
          id: "ai-1",
          content: "",
          tool_calls: encode(shape, write),
        },
        ...results,
      );
      show(groups[0]!.messages);
      expect(screen.getByRole("button", { name: /^1 step/ })).toBeTruthy();
      expect(screen.queryByText(/Made|Read/)).toBeNull();
      cleanup();
    }
  });

  it("leaves a result out when another call used the same ID", () => {
    const groups = restore(
      {
        type: "ai",
        id: "ai-1",
        content: "",
        tool_calls: JSON.stringify([
          { ...write, args: { ...write.args, path: "/a.md" } },
        ]),
      },
      answer({ status: "error", content: "denied" }),
      {
        type: "ai",
        id: "ai-2",
        content: "",
        tool_calls: JSON.stringify([{ id: "call-1" }]),
      },
    );
    const view = show(groups.flatMap((group) => group.messages));
    expect(screen.getByRole("button", { name: /^1 step/ })).toBeTruthy();
    expect(screen.queryByText(/Did not finish/)).toBeNull();
    expect(view.container.querySelectorAll("details")).toHaveLength(1);
  });

  it("does not bring back the calls of a cut stream", () => {
    const groups = restore({
      type: "ai",
      id: "ai-1",
      content: "Partial answer",
      response_metadata: { stream_truncated: true },
      tool_calls: JSON.stringify([bash]),
    });
    const view = show(groups[0]!.messages);
    expect(within(view.container).getByText("Partial answer")).toBeTruthy();
    expect(screen.queryByText(bash.args.description)).toBeNull();
    expect(screen.queryByRole("button", { name: /step/ })).toBeNull();
  });
});

it.each([null, {}, 42, "invalid JSON", "null", "{}", '[null,42,"x",{}]'])(
  "keeps assistant text visible with invalid tool calls %j",
  (tool_calls) => {
    const view = show([
      {
        type: "ai",
        id: "ai-invalid",
        content: "The answer survives.",
        tool_calls,
      } as unknown as Message,
    ]);
    expect(screen.getByText("The answer survives.")).toBeTruthy();
    expect(view.container.querySelector("details")).toBeNull();
  },
);
