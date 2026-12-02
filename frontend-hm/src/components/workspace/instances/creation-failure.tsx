"use client";

import type { InstanceApiError } from "@/core/agent-instances/api";
import { creationRefusal } from "@/core/agent-instances/refusals";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";

import { ExecutionNotice, ProviderSupportLink } from "./execution-notice";

export interface CreationFailure {
  type: "unconfirmed" | "refused";
  error?: InstanceApiError;
}

/** A refusal no further press of the same button can change. */
export function isFinalRefusal(error: InstanceApiError | undefined) {
  return (
    error?.reason === "synth-limit" ||
    error?.reason === "synth-owner-limit" ||
    error?.reason === "synth-none-free" ||
    error?.reason === "agents-none" ||
    error?.reason === "execution-unavailable"
  );
}

/** Setup dialogs and browser-remembered resumptions use the same refusal copy. */
export function CreationFailureNotice({
  failure,
  name,
  providerName,
  supportURL,
}: {
  failure: CreationFailure;
  name: string;
  providerName?: string | null;
  supportURL?: string | null;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const feature = useAgentInstances();
  const storage = useStorage();
  const error = failure.error;
  const administrator =
    error?.extra.administrator === true || feature.administrator === true;
  if (error?.reason === "execution-unavailable") {
    const reason =
      EXECUTION_REASONS.find((value) => value === error.executionReason) ??
      null;
    return (
      <ExecutionNotice
        area="agent"
        name={name}
        reason={reason}
        administrator={user?.system_role === "admin"}
        provider={providerName}
        supportURL={supportURL}
        storageReason={storage?.reason}
      />
    );
  }
  const sentences =
    failure.type === "unconfirmed"
      ? [t.synths.create.lost(name)]
      : (creationRefusal(
          t,
          error?.reason,
          error?.extra ?? {},
          providerName ?? t.agentInstances.providerFallback,
        ) ?? [t.synths.create.failed(name)]);
  return (
    <div role="alert">
      {sentences.map((sentence) => (
        <p key={sentence}>{sentence}</p>
      ))}
      {administrator &&
        (error?.reason === "synth-limit" ||
          error?.reason === "synth-none-free") && (
          <ProviderSupportLink
            provider={providerName}
            supportURL={supportURL}
          />
        )}
    </div>
  );
}
