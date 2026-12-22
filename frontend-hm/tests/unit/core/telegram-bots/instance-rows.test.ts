import { describe, expect, it } from "@rstest/core";

import { CLOSED_TELEGRAM } from "@/core/features/api";
import { rowOf, targetRowsOf } from "@/core/telegram-bots/rows";

import { synthView } from "../../../fixtures/synth";
import { bot } from "../../components/workspace/telegram/support";

const instance = synthView({ id: "agent-a", name: "Mira" });
const feature = {
  ...CLOSED_TELEGRAM,
  known: true,
  enabled: true,
  bots: "ready" as const,
};
const linked = () => bot({ agent_kind: "instance", agent_ref: instance.id });
const row = (change: Partial<Parameters<typeof rowOf>[0]> = {}) =>
  rowOf({
    name: instance.name,
    bot: linked(),
    feature,
    reader: { admin: false, provider: "Acme" },
    now: Date.now(),
    instance,
    ...change,
  });
describe("instance Telegram rows", () => {
  it.each([
    [15, "policy_off", "shared", "active", "state.notAllowed", []],
    [
      19,
      "agent_unavailable",
      "owner",
      "suspended",
      "state.paused",
      ["action.open"],
    ],
  ] as const)(
    "row %s follows current health and status",
    (number, health, access, status, key, buttons) => {
      const view = row({
        bot: { ...linked(), health },
        instance: { ...instance, access, status },
      });
      expect(view.row).toBe(number);
      expect(view.lines.map((l) => l.key)).toEqual([key]);
      expect(view.buttons).toEqual(buttons);
    },
  );
  it.each([
    ["owner", "action.changePolicy"],
    ["shared", "action.connect"],
  ] as const)(
    "without a bot, the choice that stops Connect is offered to the %s",
    (access, button) => {
      const view = row({
        bot: null,
        instance: { ...instance, access },
        offByPolicy: true,
      });
      expect(view.row).toBe(2);
      expect(view.buttons).toEqual([button]);
    },
  );
  it("shows lost access without the synth and permits a cleared health to recover", () => {
    expect(
      row({ bot: { ...linked(), health: "agent_unavailable" }, instance: null })
        .row,
    ).toBe(16);
    expect(row({ bot: { ...linked(), health: "agent_unavailable" } }).row).toBe(
      29,
    );
  });
  it("execution outage precedes delivery degradation and protection", () => {
    const view = row({
      bot: { ...linked(), delivery_failed: 1, policy: "protected" },
      execution: { execution: "unavailable", reason: "operator-hold" },
    });
    expect(view.row).toBe(25);
    expect(view.lines[0]?.key).toBe("state.cannotWork");
    expect(row({ bot: { ...linked(), policy: "protected" } }).row).toBe(28);
    expect(
      row({
        bot: {
          ...linked(),
          acts_paused_since: new Date().toISOString(),
          policy: "protected",
        },
        execution: { execution: "unavailable", reason: "operator-hold" },
      }).row,
    ).toBe(24);
  });
  it("orders chat, own synths, synths shared with the person, custom agents, then inaccessible bots", () => {
    const entries = [
      { ...instance, id: "other", name: "A", access: "shared" as const },
      { ...instance, id: "own", name: "Z" },
      { ...instance, id: "second", name: "B", access: "shared" as const },
      { ...instance, id: "deleted", status: "deleted" as const },
    ];
    const rows = targetRowsOf({
      chatName: "HartMesh",
      agentNames: ["Custom"],
      bots: [
        bot({ agent_kind: "instance", agent_ref: "lost", agent_name: "Lost" }),
      ],
      instances: entries,
    });
    expect(rows.map((r) => r.name)).toEqual([
      "HartMesh",
      "Z",
      "A",
      "B",
      "Custom",
      "Lost",
    ]);
    expect(rows.at(-1)?.target).toEqual({
      kind: "agent",
      id: "lost",
      name: "Lost",
    });
  });
});

it.each([
  [19, { ...instance, status: "suspended" as const }],
  [16, null],
] as const)(
  "current instance authority shows row %s before health reconciliation",
  (expected, current) => {
    expect(row({ instance: current }).row).toBe(expected);
    expect(
      row({ instance: current, bot: { ...linked(), policy: "protected" } }).row,
    ).toBe(expected);
    expect(
      row({ instance: current, bot: { ...linked(), health: "conflict" } }).row,
    ).toBe(11);
  },
);
