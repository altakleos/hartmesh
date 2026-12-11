import { beforeEach, expect, rs, test } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "/backend" }));

import {
  connectionCallsOf,
  connectionCallText,
  fetchConnectionCalls,
} from "@/core/agent-instances/connection-calls";
import { fetch } from "@/core/api/fetcher";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

const event = (changes: Record<string, unknown>) => ({ content: { changes } });

const request = rs.mocked(fetch);

beforeEach(() => {
  request.mockReset();
});

function receipt(seq: number, callId: string, outcome: string) {
  return {
    seq,
    ...event({
      call_id: callId,
      connection_name: "Calendar",
      outcome,
      reason: outcome === "refused" ? "not-given" : null,
    }),
  };
}

function firstPage() {
  const first = Array.from({ length: 1_998 }, (_, i) =>
    receipt(3 * i + 1, `call-${Math.floor(i / 2)}`, i % 2 ? "made" : "sending"),
  );
  return [
    ...first,
    receipt(6_000, "complete-later", "sending"),
    receipt(6_003, "other", "sending"),
  ];
}

test("reads later receipts and replaces an earlier sending outcome across pages", async () => {
  request
    .mockResolvedValueOnce(Response.json(firstPage()))
    .mockResolvedValueOnce(
      Response.json([
        receipt(6_009, "other", "made"),
        receipt(6_012, "complete-later", "refused"),
        receipt(6_021, "only-on-page-two", "sending"),
        receipt(6_024, "only-on-page-two", "made"),
      ]),
    );

  const calls = await fetchConnectionCalls(
    "synth/thread",
    "run#1",
    new AbortController().signal,
  );

  expect(calls.get("complete-later")).toEqual({
    connection: "Calendar",
    outcome: "refused",
    reason: "not-given",
  });
  expect(calls.get("only-on-page-two")?.outcome).toBe("made");
  expect(calls.get("call-0")?.outcome).toBe("made");
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/backend/api/threads/synth%2Fthread/runs/run%231/events?event_types=middleware%3Aconnection_call&limit=2000",
    "/backend/api/threads/synth%2Fthread/runs/run%231/events?event_types=middleware%3Aconnection_call&limit=2000&after_seq=6003",
  ]);
});

test("does not return a partial result when the cursor stalls", async () => {
  const fullPage = firstPage();
  request
    .mockResolvedValueOnce(Response.json(fullPage))
    .mockResolvedValueOnce(Response.json(fullPage));

  await expect(
    fetchConnectionCalls("thread", "run", new AbortController().signal),
  ).rejects.toThrow("Connection receipt cursor did not advance");
  expect(request).toHaveBeenCalledTimes(2);
});

test("does not keep the first page when access to a later page is denied", async () => {
  request
    .mockResolvedValueOnce(Response.json(firstPage()))
    .mockResolvedValueOnce(new Response(null, { status: 403 }));

  await expect(
    fetchConnectionCalls("thread", "run", new AbortController().signal),
  ).rejects.toMatchObject({ status: 403 });
  expect(request).toHaveBeenCalledTimes(2);
});

test("retiring the query discards a late continuation page", async () => {
  let markSecondStarted!: () => void;
  const secondStarted = new Promise<void>((resolve) => {
    markSecondStarted = resolve;
  });
  let finishSecondResponse!: (response: Response) => void;
  const secondResponse = new Promise<Response>((resolve) => {
    finishSecondResponse = resolve;
  });
  request
    .mockResolvedValueOnce(Response.json(firstPage()))
    .mockImplementationOnce(async () => {
      markSecondStarted();
      return secondResponse;
    });

  const controller = new AbortController();
  const result = fetchConnectionCalls("thread", "run", controller.signal);
  const rejected = expect(result).rejects.toThrow();
  await secondStarted;
  controller.abort();
  finishSecondResponse(Response.json([receipt(6_009, "other", "made")]));

  await rejected;
  expect(request.mock.calls[1]?.[1]?.signal?.aborted).toBe(true);
  expect(request).toHaveBeenCalledTimes(2);
});

test("the last record of each call decides what its line says", () => {
  const calls = connectionCallsOf([
    event({ call_id: "a", connection_name: "Calendar", outcome: "started" }),
    event({ call_id: "b", connection_name: "Mail", outcome: "succeeded" }),
    event({
      call_id: "a",
      connection_name: "Calendar",
      outcome: "refused",
      reason: "removed",
    }),
    event({ call_id: "c", outcome: "succeeded" }),
    { content: null },
    null,
  ]);
  expect([...calls]).toEqual([
    ["a", { connection: "Calendar", outcome: "refused", reason: "removed" }],
    ["b", { connection: "Mail", outcome: "succeeded", reason: null }],
  ]);
  expect(connectionCallsOf({ events: [] }).size).toBe(0);
});
test.each([
  ["en-US", enUS],
  ["zh-CN", zhCN],
] as const)(
  "says in %s which connection was used, or why it was not",
  (_, t) => {
    const say = (outcome: string, reason: string | null = null) =>
      connectionCallText(
        t,
        { connection: "Calendar", outcome, reason },
        "Nova",
      );
    const copy = t.synths.connections.callRefused;
    for (const outcome of ["started", "succeeded", "unknown"])
      expect(say(outcome)).toBe(t.synths.conversation.usedCompany("Calendar"));
    for (const outcome of ["refused", "failed"])
      for (const [reason, text] of [
        ["no-longer-offered", copy.noLongerOffered("Calendar")],
        ["busy", copy.busy("Calendar")],
        ["tool-not-offered", copy.toolNotOffered("Calendar")],
        ["needs-reconnect", ""],
        ["removed", copy.changed("Calendar")],
        ["switched-off", copy.changed("Calendar")],
        ["not-given", copy.notSwitchedOn("Calendar", "Nova")],
        ["bad-token-format", copy.token("Calendar")],
        ["needs-new-token", copy.token("Calendar")],
        ["address-not-public", copy.address("Calendar")],
        ["not-mcp", copy.notConnection("Calendar")],
        ["something-new", copy.other("Calendar", "Nova")],
        [null, copy.other("Calendar", "Nova")],
      ] as const)
        expect(say(outcome, reason)).toBe(text);
  },
);

test("uses the catalogue name for a company call", () => {
  expect(
    connectionCallsOf([
      event({
        call_id: "c",
        connection_name: "sample-mail",
        service_name: "Sample Mail",
        outcome: "succeeded",
      }),
    ]).get("c")?.connection,
  ).toBe("Sample Mail");
});

test("a personal use and reconnect refusal are relative to the reader", () => {
  const changes = {
    call_id: "c",
    connection_name: "my_sample-mail",
    service_name: "Sample Mail",
    scope: "personal",
    owner_user_id: "ben",
    outcome: "completed",
  };
  const read = (more = {}) =>
    connectionCallsOf([{ content: { changes: { ...changes, ...more } } }]).get(
      "c",
    )!;
  expect(
    connectionCallText(enUS, read(), "Research", {
      viewer: "ben",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toBe("Used your Sample Mail");
  expect(
    connectionCallText(enUS, read(), "Research", {
      viewer: "ana",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toBe("Used Ben's Sample Mail");
  const failed = read({
    outcome: "refused",
    reason: "needs-reconnect",
    ask_administrator: true,
  });
  expect(
    connectionCallText(enUS, failed, "Research", {
      viewer: "ana",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toContain("An administrator must act first");
  expect(
    connectionCallText(enUS, failed, "Research", {
      viewer: "ben",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toBe("");
  expect(
    connectionCallText(zhCN, read(), "Research", {
      viewer: "ana",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toContain("Ben 的 Sample Mail");
});
