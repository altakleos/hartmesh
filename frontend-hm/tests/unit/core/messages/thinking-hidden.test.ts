import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { getRunTurnResultsByGroupIndex } from "@/core/messages/run-duration";
import { getMessageGroups } from "@/core/messages/utils";

const question = {
  id: "h",
  type: "human",
  content: "Hello",
  run_id: "r",
} as unknown as Message;

/** A reply whose thinking was left out and that has nothing else. */
const hidden = {
  id: "a",
  type: "ai",
  content: "",
  run_id: "r",
  additional_kwargs: { thinking_hidden: true, turn_outcome: "stopped" },
} as unknown as Message;

describe("a reply that only ever thought", () => {
  test("keeps its place once the turn is over, so it can say how it ended", () => {
    const groups = getMessageGroups([question, hidden]);
    expect(groups.map((group) => group.type)).toEqual(["human", "assistant"]);
    expect(getRunTurnResultsByGroupIndex(groups)[1]).toEqual([
      { runId: "r", outcome: "stopped" },
    ]);
  });

  test("draws nothing while the turn runs, where the working sign stands", () => {
    const groups = getMessageGroups([question, hidden], {
      isCurrentTurnLoading: true,
    });
    expect(groups.map((group) => group.type)).toEqual(["human"]);
  });

  test("draws nothing of its own when the turn went on", () => {
    const next = {
      id: "b",
      type: "ai",
      content: "Done",
      run_id: "r",
    } as unknown as Message;
    const groups = getMessageGroups([question, hidden, next]);
    expect(groups.map((group) => group.type)).toEqual(["human", "assistant"]);
    expect(groups[1]!.messages.map((message) => message.id)).toEqual(["b"]);
  });

  test("an empty reply that hid nothing stays unshown", () => {
    const empty = { ...hidden, additional_kwargs: {} } as Message;
    expect(getMessageGroups([question, empty]).map((g) => g.type)).toEqual([
      "human",
    ]);
  });
});
