import { AIMessageChunk } from "@langchain/core/messages";
import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

rs.mock("@/components/workspace/artifacts", () => ({
  useArtifacts: () => ({
    artifacts: [],
    setArtifacts: () => undefined,
    selectedArtifact: null,
    autoSelect: false,
    select: () => undefined,
    deselect: () => undefined,
    open: false,
    autoOpen: false,
    setOpen: () => undefined,
  }),
}));
// Happy DOM 21 rejects a cancelled animation's `finished` promise.
rs.mock("@/components/workspace/flip-display", () => ({
  FlipDisplay: (props: Parameters<typeof StaticFlipDisplay>[0]) => (
    <StaticFlipDisplay {...props} />
  ),
}));

import { MessageGroup } from "@/components/workspace/messages/message-group";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { FlipDisplay as StaticFlipDisplay } from "../../../helpers/flip-display";

const line = "Looked in its memory";

afterEach(cleanup);

// The arguments here are readable on purpose: none of them may reach the page.
const lookup = (id: string, name = "memory_search") => ({
  id,
  name,
  args: { query: "SECRET-QUESTION", description: "SECRET-QUESTION" },
});
const ai = (
  id: string,
  calls: { id: string; name: string; args: Record<string, unknown> }[],
  lookups: string[] = calls.map((call) => call.id),
  extra: Record<string, unknown> = {},
): Message => ({
  id,
  type: "ai",
  content: "",
  tool_calls: calls,
  additional_kwargs: { deerflow_lookups: lookups, ...extra },
});
const result = (id: string, extra: object = {}): Message => ({
  id: `result-${id}`,
  type: "tool",
  tool_call_id: id,
  name: "memory_search",
  content: "SECRET-RESULT",
  ...extra,
});

function show(
  messages: Message[],
  {
    replySteps = false,
    isLoading = false,
    locale = "en-US" as "en-US" | "zh-CN",
  } = {},
) {
  return render(
    <I18nContext.Provider
      value={{
        locale,
        setLocale: () => undefined,
        t: locale === "zh-CN" ? zhCN : enUS,
      }}
    >
      <MessageGroup
        messages={messages}
        replySteps={replySteps}
        isLoading={isLoading}
      />
    </I18nContext.Provider>,
  );
}

const openSteps = () =>
  fireEvent.click(screen.getByRole("button", { name: /Show the steps/ }));

function expectNothingPrivate(container: HTMLElement) {
  expect(container.innerHTML).not.toContain("SECRET");
  expect(container.textContent).not.toContain("memory_search");
  expect(container.textContent).not.toContain("memory_get");
}

describe.each([false, true])("a lookup in memory, replySteps %s", (reply) => {
  const open = () => {
    if (reply) openSteps();
  };

  it.each([
    ["running", [ai("a", [lookup("l1")])], true],
    ["over", [ai("a", [lookup("l1")]), result("l1")], false],
    ["stopped without a result", [ai("a", [lookup("l1")])], false],
    [
      "answered with an error",
      [ai("a", [lookup("l1")]), result("l1", { status: "error" })],
      false,
    ],
    ["by id", [ai("a", [lookup("l1", "memory_get")]), result("l1")], false],
  ])("is one plain line when %s", (_, messages, isLoading) => {
    const view = show(messages, { replySteps: reply, isLoading });
    open();

    expect(screen.getAllByText(line)).toHaveLength(1);
    expect(view.container.querySelector("details, summary")).toBeNull();
    fireEvent.click(screen.getByText(line));
    expectNothingPrivate(view.container);
    expect(view.container.textContent).not.toContain("Did not finish");
  });

  it("is written in Chinese too", () => {
    show([ai("a", [lookup("l1")])], {
      replySteps: reply,
      locale: "zh-CN",
    });
    if (reply) {
      fireEvent.click(screen.getByRole("button", { name: /1/ }));
    }

    expect(screen.getByText("查看了它的记忆")).toBeTruthy();
  });

  it("is one line for lookups that follow each other directly", () => {
    const view = show(
      [
        ai("a", [lookup("l1"), lookup("l2")]),
        result("l1"),
        result("l2"),
        ai("b", [lookup("l3")]),
      ],
      { replySteps: reply },
    );
    if (reply) {
      expect(screen.getByRole("button", { name: /^1 step ·/ })).toBeTruthy();
    }
    open();

    expect(screen.getAllByText(line)).toHaveLength(1);
    expectNothingPrivate(view.container);
  });

  it("stands beside an ordinary tool, and again after it", () => {
    show(
      [
        ai(
          "a",
          [
            lookup("l1"),
            { id: "t1", name: "memory_search", args: {} },
            lookup("l2"),
          ],
          ["l1", "l2"],
        ),
      ],
      { replySteps: reply },
    );
    if (reply) {
      expect(screen.getByRole("button", { name: /^3 steps/ })).toBeTruthy();
      openSteps();
    } else {
      fireEvent.click(screen.getByText(/more steps?/));
    }

    expect(screen.getAllByText(line)).toHaveLength(2);
    // The installation's own tool of the same name stays an ordinary tool.
    expect(
      screen.getAllByText('Use "memory_search" tool').length,
    ).toBeGreaterThan(0);
  });
});

describe("a lookup among the steps of a reply", () => {
  it("is one line when only text the list leaves out came between", () => {
    show(
      [
        ai("a", [lookup("l1")]),
        { ...ai("b", [lookup("l2")]), content: "Trying other words." },
      ],
      { replySteps: true },
    );
    openSteps();

    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });

  it("is told from the message, not from a mark on another message", () => {
    show(
      [
        ai("a", [lookup("l1")]),
        ai("b", [{ id: "t1", name: "memory_search", args: {} }], []),
      ],
      { replySteps: true },
    );
    openSteps();

    expect(screen.getAllByText(line)).toHaveLength(1);
    expect(screen.getAllByText('Use "memory_search" tool')).toHaveLength(2);
  });

  it("shows nothing for a lookup the model wrote badly", () => {
    const view = show(
      [
        {
          ...ai("a", [], ["bad"]),
          content: "Checking.",
          invalid_tool_calls: [
            { id: "bad", name: "memory_search", args: "SECRET-QUESTION" },
          ],
        } as unknown as Message,
      ],
      { replySteps: true },
    );

    expectNothingPrivate(view.container);
    expect(screen.queryByRole("button", { name: /step/ })).toBeNull();
  });

  it("is the same line while the call arrives in pieces", () => {
    const piece = (fields: object) =>
      new AIMessageChunk({ id: "live", content: "", ...fields });
    const named = (id: string, index: number) =>
      piece({
        tool_call_chunks: [{ id, index, name: "memory_search", args: "" }],
        additional_kwargs: { deerflow_lookups: [id] },
      });
    const more = (index: number) =>
      piece({ tool_call_chunks: [{ index, args: "" }] });
    const joined = named("l1", 0)
      .concat(more(0))
      .concat(named("l2", 1))
      .concat(more(1));
    const { data } = joined.toDict();
    const message = { ...data, type: "ai" } as unknown as Message;

    expect(message.additional_kwargs?.deerflow_lookups).toEqual(["l1", "l2"]);
    show([message], { replySteps: true, isLoading: true });
    openSteps();

    expect(screen.getAllByText(line)).toHaveLength(1);
    expect(screen.queryByText(/Use "/)).toBeNull();
  });
});
