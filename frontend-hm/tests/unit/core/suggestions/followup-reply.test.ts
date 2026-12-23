import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { followupReplyId } from "@/core/suggestions/followup-reply";

const message = (id: string, type: string, extra: object = {}) =>
  ({ id, type, content: `${id} text`, ...extra }) as unknown as Message;
const ask = message("ask", "human");
const answer = message("answer", "ai", { run_id: "run-1" });
const kwargs = (additional_kwargs: object) => ({ additional_kwargs });

describe("followupReplyId", () => {
  test("is the finished answer that ends the latest turn", () => {
    expect(followupReplyId([ask, answer])).toBe("answer");
    expect(
      followupReplyId([
        ask,
        message("step", "ai", { tool_calls: [{ id: "c", name: "bash" }] }),
        message("result", "tool", { tool_call_id: "c" }),
        answer,
        message("note", "ai", kwargs({ hide_from_ui: true })),
      ]),
    ).toBe("answer");
  });

  test("is not known yet without one", () => {
    for (const messages of [
      [],
      [ask],
      [ask, answer, message("next", "human")],
      [ask, message("empty", "ai", { content: "" })],
      [ask, message("step", "ai", { tool_calls: "not JSON" })],
      [ask, { ...answer, ...kwargs({ turn_outcome: "running" }) } as Message],
    ])
      expect(followupReplyId(messages)).toBeUndefined();
  });

  test("is not hidden by the page's own copy of the question it answers", () => {
    const copy = (id: string | undefined, content = ask.content) =>
      ({ id, type: "human", content }) as Message;
    expect(followupReplyId([ask, answer, copy("opt-human-1")])).toBe("answer");
    expect(followupReplyId([ask, answer, copy(undefined)])).toBe("answer");
    // Anything else after the reply is a new turn, which has no answer yet.
    for (const next of [
      copy("saved"),
      copy("opt-human-2", "Another question"),
      message("result", "tool", { tool_call_id: "c" }),
    ])
      expect(followupReplyId([ask, answer, next])).toBeUndefined();
  });

  test("never comes from a stopped, interrupted or failed reply", () => {
    for (const extra of [
      { turn_outcome: "stopped" },
      { turn_outcome: "interrupted" },
      { error_type: "model_failure" },
      { deerflow_error_fallback: true },
    ])
      expect(
        followupReplyId([ask, { ...answer, ...kwargs(extra) } as Message]),
      ).toBeNull();
  });

  test("an outcome or issue counts only against its own run", () => {
    const earlier = message("cut", "ai", {
      run_id: "run-0",
      ...kwargs({ turn_outcome: "interrupted" }),
    });
    expect(followupReplyId([ask, earlier, answer])).toBe("answer");
    const issue = { anchorId: "ask", kind: "interrupted" } as const;
    expect(followupReplyId([ask, answer], [{ ...issue, runId: "run-0" }])).toBe(
      "answer",
    );
    expect(
      followupReplyId([ask, answer], [{ ...issue, runId: "run-1" }]),
    ).toBeNull();
    // A live reply that does not name its run is matched by its question.
    const live = message("live", "ai");
    expect(
      followupReplyId([ask, live], [{ ...issue, runId: "run-0" }]),
    ).toBeNull();
    expect(
      followupReplyId(
        [ask, live],
        [{ ...issue, runId: "run-0", kind: "reconnecting" }],
      ),
    ).toBeUndefined();
    expect(
      followupReplyId(
        [ask, live],
        [{ ...issue, runId: "run-0", anchorId: "older" }],
      ),
    ).toBe("live");
  });
});
