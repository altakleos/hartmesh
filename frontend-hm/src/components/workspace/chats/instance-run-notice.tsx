"use client";

import { usePersonName } from "@/components/workspace/person-name";
import { refusalSentence, type Refusal } from "@/core/agent-instances/errors";
import { filesFull, synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useBranding, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import type { AgentThread } from "@/core/threads/types";

import {
  ExecutionNotice,
  ProviderSupportLink,
} from "../instances/execution-notice";

/** Only protocol fields select product copy; diagnostic prose is never rendered. */
export function InstanceRunNotice({
  binding,
  detail,
  refusal,
}: {
  binding: NonNullable<AgentThread["agent_instance"]>;
  detail: SynthDetail | null;
  refusal: Refusal;
}) {
  const { t } = useI18n();
  const branding = useBranding();
  const storage = useStorage();
  const owner = usePersonName(detail?.owner_id ?? "", true);
  const { administrator } = branding;
  const support =
    branding.providerLabel ?? t.agentInstances.administratorSupport;
  const key = refusalSentence(refusal, "conversation");
  const name = binding.name;
  const reader = {
    name,
    isOwner: detail !== null && isOwner(detail),
    owner: detail?.owner_id === null ? null : (owner ?? "…"),
  };
  // Allowing a site is refused beside its card, in the card's own words.
  if (key === "sandboxNetwork.managersOnly") return null;
  if (
    refusal.reason === "execution-unavailable" &&
    key !== "agentInstances.commandOutcomeUnknown"
  )
    return (
      <ExecutionNotice
        area="agent"
        name={name}
        reason={
          EXECUTION_REASONS.find(
            (reason) => reason === refusal.executionReason,
          ) ?? null
        }
        administrator={administrator}
        provider={branding.providerName}
        supportURL={branding.supportURL}
        storageReason={storage?.reason}
      />
    );
  let sentence: string;
  let help = false;
  switch (key) {
    case "sandboxNetwork.expired":
      sentence = t.sandboxNetwork.expired;
      break;
    case "sandboxNetwork.unapplied":
      sentence = t.sandboxNetwork.unapplied(name);
      break;
    case "agentInstances.busy":
      sentence = t.agentInstances.busy(name);
      break;
    case "agentInstances.conversationLimit":
      sentence = t.agentInstances.conversationLimit(name);
      break;
    case "agentInstances.restarting":
      sentence = t.agentInstances.restarting(name);
      break;
    case "agentInstances.startingElsewhere":
      sentence = t.agentInstances.startingElsewhere(name);
      break;
    case "runProgress.residentStartFailed":
      sentence = t.runProgress.residentStartFailed(name, support);
      help = true;
      break;
    case "synths.refusals.files-full":
      sentence = filesFull(t, reader);
      break;
    case "agentInstances.filesBusy":
      sentence = t.agentInstances.filesBusy(name);
      break;
    case "agentInstances.commandOutcomeUnknown":
      sentence = t.agentInstances.commandOutcomeUnknown(name);
      break;
    case "agentInstances.interruptedByManager":
      sentence = t.agentInstances.interruptedByManager(name);
      break;
    case "agentInstances.interruptedByRecovery":
      sentence = t.agentInstances.interruptedByRecovery(name);
      break;
    case "agentInstances.interrupted":
      sentence = t.agentInstances.interrupted(name);
      break;
    case "synths.refusals.unavailable":
      sentence = t.synths.refusals.unavailable;
      break;
    default:
      sentence =
        synthRefusal(t, refusal.reason, reader) ??
        t.agentInstances.operationError;
  }
  return (
    <div role="alert" className="space-y-2 text-sm">
      <p>{sentence}</p>
      {help && administrator && (
        <ProviderSupportLink
          provider={branding.providerName}
          supportURL={branding.supportURL}
        />
      )}
    </div>
  );
}
