import { describe, expect, it } from "@rstest/core";

import {
  CLOSED_TELEGRAM,
  type AgentInstancesFeature,
} from "@/core/features/api";
import { instanceConnectBlock } from "@/core/telegram-bots/instance-state";

import { synthDetail } from "../../../fixtures/synth";
import { listOf } from "../../components/workspace/telegram/support";

const instance = synthDetail({ name: "Mira" });
const telegram = {
  ...CLOSED_TELEGRAM,
  known: true,
  enabled: true,
  bots: "ready" as const,
};
const feature: AgentInstancesFeature = {
  known: true,
  enabled: true,
  execution: "ready",
  reason: null,
  synths: { allowed: 10, inUse: 1, perUser: 5, mine: 1 },
};
const input = { instance, telegram, feature, bots: listOf([]), canRead: true };
describe("Telegram Connect on a synth", () => {
  it("permits a paused synth and one whose files are busy", () => {
    expect(instanceConnectBlock(input)).toBeNull();
    expect(
      instanceConnectBlock({
        ...input,
        instance: synthDetail({
          status: "suspended",
          home: { state: "busy", workspace: "absent" },
        }),
      }),
    ).toBeNull();
  });
  it("shows the section, the owner's setting, availability, execution and the limit in that order", () => {
    const disabled = {
      ...input,
      instance: synthDetail({ status: "provisioning" }),
      feature: {
        ...feature,
        execution: "unavailable" as const,
        reason: "operator-hold" as const,
        synths: { ...feature.synths, allowed: 0 },
      },
      bots: listOf([], {
        limits: { per_person: 0, used: 0 },
        policies: [{ instance_id: instance.id, policy: "off" }],
      }),
    };
    expect(
      instanceConnectBlock({
        ...disabled,
        telegram: { ...telegram, enabled: false },
      })?.kind,
    ).toBe("telegram");
    expect(instanceConnectBlock(disabled)?.kind).toBe("policy");
    const noPolicy = { ...disabled, bots: { ...disabled.bots, policies: [] } };
    expect(instanceConnectBlock(noPolicy)?.kind).toBe("use");
    expect(instanceConnectBlock({ ...noPolicy, instance })?.kind).toBe("off");
    const runsOff = {
      ...noPolicy,
      instance,
      feature: { ...noPolicy.feature, synths: feature.synths },
    };
    expect(instanceConnectBlock(runsOff)).toEqual({
      kind: "execution",
      reason: "operator-hold",
    });
    expect(instanceConnectBlock({ ...runsOff, feature })?.kind).toBe("limit");
  });
  it("is offered to the owner and to a person it is shared with alike", () => {
    for (const access of ["owner", "shared"] as const)
      for (const sharing of ["private", "shared"] as const)
        expect(
          instanceConnectBlock({
            ...input,
            instance: synthDetail({ access, sharing }),
          }),
        ).toBeNull();
    expect(
      instanceConnectBlock({
        ...input,
        instance: synthDetail({
          execution: { execution: "unavailable", reason: "host-replaced" },
        }),
      }),
    ).toEqual({ kind: "execution", reason: "host-replaced" });
  });
  it("fails closed before discovery or read authority", () => {
    expect(instanceConnectBlock({ ...input, bots: undefined })?.kind).toBe(
      "loading",
    );
    expect(instanceConnectBlock({ ...input, canRead: false })?.kind).toBe(
      "ceiling",
    );
  });
});
