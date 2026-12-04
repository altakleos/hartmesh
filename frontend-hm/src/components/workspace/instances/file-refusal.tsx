"use client";

import { readRefusal } from "@/core/agent-instances/errors";
import {
  filesFull,
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding, useStorage } from "@/core/features";
import { EXECUTION_REASONS } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { formatUploadSize } from "@/core/uploads/file-validation";

import { ExecutionNotice } from "./execution-notice";

export function AgentFileRefusal({
  reader,
  error,
  file,
  action = false,
  unavailableMessage,
  place = "files",
}: {
  reader: RefusalReader;
  error: unknown;
  file?: string;
  action?: boolean;
  unavailableMessage?: string;
  place?: "files" | "conversation";
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const branding = useBranding();
  const storage = useStorage();
  const name = reader.name;
  const copy =
    place === "conversation"
      ? { ...t.agentInstances.files, ...t.inputBox.agentFile }
      : t.agentInstances.files;
  const refusal = readRefusal(error);
  if (refusal?.reason === "execution-unavailable")
    return (
      <ExecutionNotice
        area="agent"
        message={unavailableMessage}
        name={name}
        reason={
          EXECUTION_REASONS.find(
            (reason) => reason === refusal.executionReason,
          ) ?? null
        }
        administrator={user?.system_role === "admin"}
        provider={branding.providerName}
        supportURL={branding.supportURL}
        storageReason={storage?.reason}
      />
    );
  let message: string;
  switch (refusal?.reason) {
    case "file-too-large": {
      const bytes = refusal.extra.max_bytes;
      message = copy.tooLarge(
        file ?? "",
        formatUploadSize(
          typeof bytes === "number" && bytes > 0 && Number.isFinite(bytes)
            ? bytes
            : 64 * 1024 * 1024,
        ),
      );
      break;
    }
    case "files-full":
      message = filesFull(t, reader);
      break;
    case "storage-busy":
      message = t.agentInstances.filesBusy(name);
      break;
    case "file-write-failed":
      message =
        refusal.extra.file_outcome === "unconfirmed"
          ? place === "conversation"
            ? copy.unconfirmedUpload(file ?? "", name)
            : copy.unconfirmedChange
          : action
            ? copy.actionFailed
            : copy.refused(file ?? "");
      break;
    case "invalid-name":
      message = copy.invalidName;
      break;
    case "reserved-path":
      message = copy.reserved(name);
      break;
    case "name-collision":
      message = copy.nameTaken;
      break;
    case "file-changed":
      message = copy.fileChanged;
      break;
    case "directory-not-empty":
      message = copy.folderNotEmpty;
      break;
    case "not-found":
      message = copy.notFound;
      break;
    default:
      message =
        synthRefusal(t, refusal?.reason, reader, { file: file ?? "" }) ??
        (refusal
          ? t.agentInstances.operationError
          : error &&
              typeof error === "object" &&
              "status" in error &&
              (error.status === 403 || error.status === 404)
            ? copy.noAccess(name)
            : action
              ? copy.actionFailed
              : copy.refused(file ?? ""));
  }
  return (
    <div role="alert">
      <p>{message}</p>
    </div>
  );
}
