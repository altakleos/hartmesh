import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import {
  focusManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import { createElement, type PropsWithChildren } from "react";

import {
  deriveHumanInputThreadState,
  latestNetworkOutcome,
} from "@/core/messages/human-input";
import { useThreadHistory } from "@/core/threads/hooks";

rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({
    t: { chat: { conversationLoadFailed: "Not loaded" } },
  }),
}));
rs.mock("@/core/auth/session-lost", () => ({
  sessionLost: () => Promise.resolve("#signed-out"),
}));

const emptyPage = () =>
  new Response(
    JSON.stringify({ data: [], has_more: false, next_before_seq: null }),
  );
const refusal = (status: number) => () =>
  new Response(JSON.stringify({ detail: "No" }), { status });
const lost = () => {
  throw new TypeError("Failed to fetch");
};

/** Answers the reads in order; the last answer repeats. */
function serve(...answers: Array<() => Response>) {
  const reads: string[] = [];
  rs.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const answer = answers[Math.min(reads.length, answers.length - 1)]!;
    reads.push(input instanceof Request ? input.url : input.toString());
    return answer();
  });
  return reads;
}

function open(threadId = "thread-a", initialReadDeadline = true) {
  const client = new QueryClient();
  return renderHook(
    (id: string) => useThreadHistory(id, { initialReadDeadline }),
    {
      initialProps: threadId,
      wrapper: ({ children }: PropsWithChildren) =>
        createElement(QueryClientProvider, { client }, children),
    },
  );
}

const pass = (ms: number) => act(() => rs.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});

afterEach(() => {
  cleanup();
  focusManager.setFocused(undefined);
  rs.useRealTimers();
  rs.unstubAllGlobals();
});

for (const [name, failure] of [
  ["a lost request", lost],
  ["502", refusal(502)],
  ["503", refusal(503)],
  ["504", refusal(504)],
] as const) {
  test(`opening reads again after ${name}`, async () => {
    const reads = serve(failure, emptyPage);
    const view = open();
    await pass(0);
    expect(view.result.current.loading).toBe(true);
    expect(view.result.current.initialFailure).toBe(false);
    await pass(499);
    expect(reads).toHaveLength(1);
    await pass(1);
    expect(reads).toHaveLength(2);
    await pass(10); // the answer reaches the screen
    expect(view.result.current.loading).toBe(false);
    expect(view.result.current.initialFailure).toBe(false);
  });
}

test.each(["expired", "unapplied", "confirmed"])(
  "reopened website choice with no assistant text (%s)",
  async (outcome) => {
    const row = {
      seq: 1,
      run_id: "question",
      content: {
        type: "tool",
        id: "card",
        content: "",
        artifact: {
          human_input: {
            version: 1,
            kind: "human_input_request",
            request_id: "website",
            source: "sandbox_network",
            input_mode: "single_choice",
            question: "Allow?",
            options: [
              { id: "allow_temporary", value: "Allow", label: "Allow" },
            ],
          },
        },
      },
    };
    const reply = {
      seq: 2,
      run_id: "answer",
      network_outcome: outcome,
      content: {
        type: "human",
        id: "answer",
        content: "Allow",
        additional_kwargs: {
          hide_from_ui: true,
          human_input_response: {
            version: 1,
            kind: "human_input_response",
            source: "sandbox_network",
            request_id: "website",
            response_kind: "option",
            option_id: "allow_temporary",
            value: "Allow",
          },
        },
      },
    };
    const page = (data: unknown[]) => () =>
      Response.json({ data, has_more: false, next_before_seq: null });
    serve(page([row, reply]), page([{ ...row, network_outcome: "expired" }]));
    const view = open();
    await pass(10);
    const { networkOutcomes, messages } = view.result.current;
    expect(latestNetworkOutcome(messages, networkOutcomes, () => false)).toBe(
      outcome === "confirmed" ? undefined : outcome,
    );
    expect(
      latestNetworkOutcome(
        [...messages, { type: "human", content: "New question" }],
        networkOutcomes,
        () => false,
      ),
    ).toBeUndefined();
    view.rerender("thread-b");
    await pass(10);
    expect(view.result.current.networkOutcomes.get("website")).toBe("expired");
    expect(
      deriveHumanInputThreadState(view.result.current.messages)
        .answeredResponses.size,
    ).toBe(0);
  },
);

test("says it failed only after three further tries, each after a longer pause", async () => {
  const reads = serve(refusal(503));
  const view = open();
  await pass(0);
  for (const [pause, count] of [
    [500, 2],
    [1_000, 3],
    [2_000, 4],
  ] as const) {
    await pass(pause - 1);
    expect(reads).toHaveLength(count - 1);
    expect(view.result.current.loading).toBe(true);
    expect(view.result.current.initialFailure).toBe(false);
    await pass(1);
    expect(reads).toHaveLength(count);
  }
  await pass(10);
  expect(view.result.current.initialFailure).toBe(true);
  await pass(60_000);
  expect(reads).toHaveLength(4);
});

for (const status of [401, 403, 404, 409, 500]) {
  test(`${status} is final`, async () => {
    const reads = serve(refusal(status));
    const view = open();
    await pass(60_000);
    expect(reads).toHaveLength(1);
    expect(view.result.current.initialFailure).toBe(true);
  });
}

test("a read that is not the opening one keeps the library's tries", async () => {
  const reads = serve(refusal(500));
  open("thread-a", false);
  await pass(60_000);
  expect(reads).toHaveLength(4);
});

test("leaving the conversation ends the tries", async () => {
  const reads = serve(refusal(503));
  const view = open();
  await pass(0);
  view.unmount();
  await pass(60_000);
  expect(reads).toHaveLength(1);
});

test("opening another conversation ends the tries of the first", async () => {
  const reads = serve(lost, emptyPage);
  const view = open();
  await pass(0);
  view.rerender("thread-b");
  await pass(60_000);
  expect(reads.map((url) => /thread-[ab]/.exec(url)?.[0])).toEqual([
    "thread-a",
    "thread-b",
  ]);
});

test("a try that waits for a hidden tab still counts as loading", async () => {
  serve(refusal(503), emptyPage);
  const view = open();
  await pass(0);
  act(() => focusManager.setFocused(false));
  await pass(10_000);
  expect(view.result.current.loading).toBe(true);
  expect(view.result.current.initialFailure).toBe(false);
  act(() => focusManager.setFocused(true));
  await pass(0);
  expect(view.result.current.loading).toBe(false);
});
