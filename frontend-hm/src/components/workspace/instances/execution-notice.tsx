"use client";

import {
  STORAGE_REASONS,
  validateProviderSupportURL,
  type ExecutionReason,
  type StorageReason,
} from "@/core/features/api";
import {
  STORAGE_REFERENCES,
  storageReasonSentence,
} from "@/core/file-areas/storage-state";
import { useI18n } from "@/core/i18n/hooks";
import { providerForReader } from "@/core/product/provider-display";
import { cn } from "@/lib/utils";

export function ProviderSupportLink({
  provider,
  supportURL,
  label,
  className = "control-target inline-flex max-w-full items-center [overflow-wrap:anywhere]",
}: {
  provider?: string | null;
  supportURL?: string | null;
  label?: string;
  className?: string;
}) {
  const { t } = useI18n();
  const url = validateProviderSupportURL(supportURL);
  return url && provider ? (
    <a
      className={cn("text-sm underline", className)}
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      referrerPolicy="no-referrer"
    >
      {label ?? t.workspace.providerSupport(provider)}
    </a>
  ) : null;
}

export function FileRefusalHelp({
  administrator,
  provider,
  supportURL,
  reason,
}: {
  administrator: boolean;
  provider?: string | null;
  supportURL?: string | null;
  reason?: StorageReason | "space-unverified" | null;
}) {
  const { t } = useI18n();
  const { providerLabel } = providerForReader(
    administrator ? "admin" : undefined,
    null,
    t.agentInstances.providerFallback,
    { providerName: provider ?? null, supportURL: supportURL ?? null },
  );
  if (reason === undefined)
    return administrator ? (
      <ProviderSupportLink provider={provider} supportURL={supportURL} />
    ) : null;
  if (!providerLabel) return <p>{t.agentInstances.unavailable.askAdmin}</p>;
  const reference =
    reason === "space-unverified"
      ? "files-unchecked"
      : reason === null
        ? null
        : STORAGE_REFERENCES[reason];
  return (
    <>
      <p>{t.agentInstances.unavailable.next(providerLabel)}</p>
      <ProviderSupportLink provider={provider} supportURL={supportURL} />
      {reference && (
        <p className="text-muted-foreground">
          {t.agentInstances.unavailable.reference(reference)}
        </p>
      )}
    </>
  );
}

function isStorageReason(
  reason: StorageReason | ExecutionReason | null,
): reason is StorageReason {
  return STORAGE_REASONS.some((value) => value === reason);
}

/** File and agent notices share support wording without exposing internal codes. */
export function ExecutionNotice({
  reason,
  message,
  announce = true,
  operatorHoldMessage,
  memberHelp,
  administrator,
  provider,
  supportURL,
  area = "files",
  name: agentName,
  storageReason,
  sentenceOnly = false,
  busy = false,
}: {
  reason: StorageReason | ExecutionReason | null;
  message?: string;
  announce?: boolean;
  operatorHoldMessage?: string;
  memberHelp?: string;
  administrator: boolean;
  provider?: string | null;
  supportURL?: string | null;
  area?: "files" | "agent";
  name?: string;
  storageReason?: StorageReason | null;
  sentenceOnly?: boolean;
  busy?: boolean;
}) {
  const { t } = useI18n();
  const { providerLabel: name } = providerForReader(
    administrator ? "admin" : undefined,
    null,
    t.agentInstances.providerFallback,
    { providerName: provider ?? null, supportURL: supportURL ?? null },
  );
  const underlying =
    reason === "storage-unavailable" ? (storageReason ?? null) : reason;
  const unavailable = t.agentInstances.unavailable;
  let sentence: string;
  let reference: string | null = null;
  let agentsWait = false;
  let plain = false;
  if (area === "agent") {
    if (busy && agentName && reason === null) {
      sentence = t.agentInstances.filesBusy(agentName);
      plain = true;
    } else if (reason === "operator-hold") {
      sentence = operatorHoldMessage ?? unavailable.agentsPaused(name);
      plain = true;
    } else if (reason === "agents-none") {
      sentence = t.sidebar.synthsOff;
      plain = true;
    } else if (reason === "host-replaced" && agentName) {
      sentence = unavailable.serverMoved(agentName, name);
      reference = "server-moved";
    } else if (reason === "space-unverified" && agentName) {
      sentence = unavailable.filesUnchecked(agentName);
      reference = "files-unchecked";
    } else if (isStorageReason(underlying)) {
      sentence =
        underlying === "host-unqualified"
          ? unavailable.serverNotReady
          : underlying === "admission-failed"
            ? unavailable.serverCheckFailed
            : storageReasonSentence(underlying, t, {
                area: "files",
                support: name ?? t.agentInstances.administratorSupport,
                administrator,
              });
      reference = STORAGE_REFERENCES[underlying];
      agentsWait =
        underlying === "disk-too-small" ||
        underlying === "storage-pool-missing" ||
        underlying === "inventory-unreadable";
    } else {
      sentence = message ?? t.sidebar.synthsUnavailable;
      plain = true;
    }
  } else {
    const filesReason = isStorageReason(underlying) ? underlying : null;
    sentence =
      message ??
      (reason === "space-unverified"
        ? t.chat.myFilesUnchecked
        : storageReasonSentence(filesReason, t, {
            area: "files",
            support: name ?? t.agentInstances.administratorSupport,
            administrator,
          }));
    reference =
      reason === "space-unverified"
        ? "files-unchecked"
        : filesReason
          ? STORAGE_REFERENCES[filesReason]
          : null;
  }
  if (sentenceOnly) return sentence;
  return (
    <div className="space-y-2 text-sm" role={announce ? "alert" : undefined}>
      <p>{sentence}</p>
      {agentsWait && <p>{unavailable.agentsWait}</p>}
      {!plain &&
        (name ? (
          <>
            <p>{t.agentInstances.unavailable.next(name)}</p>
            <ProviderSupportLink provider={provider} supportURL={supportURL} />
            {reference && (
              <p className="text-muted-foreground">
                {t.agentInstances.unavailable.reference(reference)}
              </p>
            )}
          </>
        ) : (
          <p>{memberHelp ?? unavailable.askAdmin}</p>
        ))}
    </div>
  );
}
