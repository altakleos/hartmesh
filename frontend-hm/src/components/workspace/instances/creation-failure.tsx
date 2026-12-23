"use client";

import { TriangleAlert } from "lucide-react";
import type { RefObject } from "react";

import type { InstanceApiError } from "@/core/agent-instances/api";
import { creationRefusal } from "@/core/agent-instances/refusals";
import { useAuth } from "@/core/auth/AuthProvider";
import { useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { providerForReader } from "@/core/product/provider-display";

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
  pageNotice,
  because,
  kept,
}: {
  failure: CreationFailure;
  name: string;
  providerName?: string | null;
  supportURL?: string | null;
  pageNotice?: RefObject<HTMLDivElement | null>;
  /** What the page itself knows to be in the way of this creation. */
  because?: string | null;
  /** How long the page keeps what was typed, where it says more than the usual sentence. */
  kept?: string;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const storage = useStorage();
  const error = failure.error;
  const { administrator, providerLabel } = providerForReader(
    user?.system_role,
    t.agentInstances.providerFallback,
    { providerName: providerName ?? null, supportURL: supportURL ?? null },
  );
  const final = failure.type === "refused" && isFinalRefusal(error);
  const reason =
    EXECUTION_REASONS.find((value) => value === error?.executionReason) ?? null;
  const executionNotice = error?.reason === "execution-unavailable";
  const copy = t.synths.create;
  const reasons =
    pageNotice && !final
      ? null
      : creationRefusal(
          t,
          error?.reason,
          { ...error?.extra, administrator },
          providerLabel,
        );
  const sentences =
    failure.type === "unconfirmed"
      ? [copy.lost(name)]
      : pageNotice && !administrator && error?.reason === "synth-none-free"
        ? [t.synths.list.noStorageMember]
        : (reasons ?? [because ?? copy.failed(name)]);
  const support = administrator &&
    (error?.reason === "synth-limit" ||
      error?.reason === "synth-none-free") && (
      <ProviderSupportLink provider={providerName} supportURL={supportURL} />
    );
  const details = executionNotice ? (
    <ExecutionNotice
      area="agent"
      name={name}
      reason={reason}
      administrator={administrator}
      provider={providerName}
      supportURL={supportURL}
      storageReason={storage?.reason}
      announce={!pageNotice}
      memberHelp={pageNotice ? t.synths.list.askAdministrator : undefined}
      operatorHoldMessage={
        pageNotice && !administrator ? t.synths.list.paused : undefined
      }
    />
  ) : pageNotice ? (
    <>
      <p>
        <strong className="font-semibold">
          {final ? copy.refused(name) : sentences[0]}
        </strong>
        {(final ? sentences : sentences.slice(1)).map((sentence) => (
          <span key={sentence}> {sentence}</span>
        ))}
        {final && <span> {kept ?? copy.kept}</span>}
      </p>
      {support}
    </>
  ) : (
    <>
      {sentences.map((sentence) => (
        <p key={sentence}>{sentence}</p>
      ))}
      {support}
    </>
  );
  if (!pageNotice)
    return executionNotice ? details : <div role="alert">{details}</div>;
  return (
    <div
      ref={pageNotice}
      tabIndex={final ? -1 : undefined}
      className="bg-bad-bg flex min-w-0 items-start gap-3 rounded-xl p-3 text-sm wrap-anywhere"
      role="alert"
    >
      <TriangleAlert className="text-bad mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-2">
        {final && executionNotice && (
          <p className="font-semibold">{copy.refused(name)}</p>
        )}
        {details}
        {final && executionNotice && <p>{kept ?? copy.kept}</p>}
      </div>
    </div>
  );
}
