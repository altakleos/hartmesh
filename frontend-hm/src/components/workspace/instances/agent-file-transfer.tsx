"use client";
import { Button } from "@/components/ui/button";
import type { AgentTransfer } from "@/core/agent-instances/file-transfers";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { useI18n } from "@/core/i18n/hooks";

import { AttachmentName } from "../attachment-name";

import { FileOperationNotice } from "./file-operation-notice";
import { AgentFileRefusal } from "./file-refusal";

export function AgentTransferRow({
  reader,
  row,
  retry,
  remove,
  disabled = false,
  conversation = false,
}: {
  reader: RefusalReader;
  row: AgentTransfer;
  retry: () => void;
  remove: () => void;
  disabled?: boolean;
  conversation?: boolean;
}) {
  const { t } = useI18n();
  const copy = conversation ? t.inputBox.agentFile : t.agentInstances.files;
  const savedName = row.result?.path.split("/").at(-1);
  return (
    <article
      data-theme-part={conversation ? "chip" : "card"}
      className="max-w-full min-w-0 space-y-2 rounded border p-3 wrap-anywhere"
    >
      <p className="font-medium">
        {conversation ? <AttachmentName name={row.file.name} /> : row.file.name}
      </p>
      {row.status === "uploading" ? (
        <>
          <p role="status">{copy.uploading(Math.round(row.percentage))}</p>
          <Button
            type="button"
            variant="outline"
            data-remove-attachment={conversation ? "" : undefined}
            onClick={remove}
          >
            {t.common.cancel}
          </Button>
        </>
      ) : row.status === "saved" ? (
        <>
          <p role="status">
            {savedName && savedName !== row.file.name
              ? copy.savedAs(savedName)
              : conversation
                ? t.inputBox.agentFile.saved
                : t.agentInstances.files.saved(reader.name)}
          </p>
          {conversation && (
            <Button
              type="button"
              variant="outline"
              data-remove-attachment={conversation ? "" : undefined}
              onClick={remove}
            >
              {t.agentInstances.remove}
            </Button>
          )}
        </>
      ) : (
        <>
          {row.check ? (
            <FileOperationNotice
              state={row.check}
              file={row.file.name}
              conversation={conversation ? reader.name : undefined}
              check={retry}
            />
          ) : (
            <AgentFileRefusal
              reader={reader}
              error={row.error}
              file={row.file.name}
              place={conversation ? "conversation" : "files"}
            />
          )}
          <div className="flex gap-2">
            {row.retryable && (
              <Button type="button" disabled={disabled} onClick={retry}>
                {t.agentInstances.retry}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              data-remove-attachment={conversation ? "" : undefined}
              onClick={remove}
            >
              {t.agentInstances.remove}
            </Button>
          </div>
        </>
      )}
    </article>
  );
}
