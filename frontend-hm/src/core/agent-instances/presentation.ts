import type {
  AgentInstancesFeature,
  ExecutionReason,
} from "@/core/features/api";

import type { LifecycleChange } from "./api";
import type { SynthDetail } from "./synths";

export function hasCeiling(
  permissions: readonly string[] | null | undefined,
  permission: string,
) {
  return (
    permissions == null ||
    permissions.some(
      (p) =>
        p === "*" || p === permission || p === `${permission.split(":")[0]}:*`,
    )
  );
}

/** Giving a synth a task takes all of these, also at the server. */
export function mayGiveTask(permissions: readonly string[] | null | undefined) {
  return ["agents:read", "agents:write", "runs:create"].every((right) =>
    hasCeiling(permissions, right),
  );
}

export function canOfferFirstSynth(
  feature: AgentInstancesFeature,
  permissions: readonly string[] | null | undefined,
): boolean {
  const { synths } = feature;
  return (
    hasCeiling(permissions, "agents:read") &&
    hasCeiling(permissions, "agents:write") &&
    feature.known &&
    feature.enabled &&
    feature.execution === "ready" &&
    feature.reason !== "agents-none" &&
    synths.mine === 0 &&
    synths.perUser > 0 &&
    synths.inUse < synths.allowed
  );
}

export interface AgentBlock {
  reason: ExecutionReason | null;
  busy: boolean;
}

/** Execution readiness is independent of whether a workspace is starting. */
export function agentBlock(
  instance: Pick<SynthDetail, "execution" | "home">,
  feature: Pick<
    AgentInstancesFeature,
    "known" | "enabled" | "execution" | "reason"
  >,
): AgentBlock | null {
  if (!feature.known || !feature.enabled || feature.execution === "unavailable")
    return { reason: feature.reason, busy: false };
  if (instance.execution.execution === "unavailable")
    return { reason: instance.execution.reason, busy: false };
  if (filesBlocked(instance)) return { reason: null, busy: true };
  return null;
}

/** Nothing opens, is sent or starts while the files are being changed or moved. */
export function filesBlocked(instance: Pick<SynthDetail, "home">): boolean {
  return ["busy", "moving"].includes(instance.home?.state ?? "");
}

/** An incomplete move does not stop Pause, Resume and Delete; nor do unchecked files stop Delete. */
export function lifecycleAllowed(
  instance: Parameters<typeof agentBlock>[0],
  feature: Parameters<typeof agentBlock>[1],
  action?: LifecycleChange["action"],
): boolean {
  const block = agentBlock(instance, feature);
  if (!block) return true;
  if (block.reason === "space-unverified") return action === "delete";
  return (
    block.busy &&
    instance.home?.state === "moving" &&
    (action === "suspend" || action === "restore" || action === "delete")
  );
}
