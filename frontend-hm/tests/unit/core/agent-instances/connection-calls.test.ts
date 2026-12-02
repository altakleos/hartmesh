import { expect, test } from "@rstest/core";

import {
  connectionCallsOf,
  connectionCallText,
} from "@/core/agent-instances/connection-calls";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

const event = (changes: Record<string, unknown>) => ({ content: { changes } });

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
        connection_name: "gmail",
        service_name: "Gmail",
        outcome: "succeeded",
      }),
    ]).get("c")?.connection,
  ).toBe("Gmail");
});

test("a personal use and reconnect refusal are relative to the reader", () => {
  const changes = {
    call_id: "c",
    connection_name: "my_gmail",
    service_name: "Gmail",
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
  ).toBe("Used your Gmail");
  expect(
    connectionCallText(enUS, read(), "Research", {
      viewer: "ana",
      person: "Ben",
      product: "HartMesh",
    }),
  ).toBe("Used Ben's Gmail");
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
  ).toContain("Ben 的 Gmail");
});
