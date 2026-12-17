"use client";

import { Button } from "@/components/ui/button";
import { AgentTransferRow } from "@/components/workspace/instances/agent-file-transfer";
import type { useConversationAttachments } from "@/core/agent-instances/conversation-attachments";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { useI18n } from "@/core/i18n/hooks";

import { AttachmentName } from "../attachment-name";

export function ConversationAttachmentChips({
  reader,
  files,
  disabled,
}: {
  reader: RefusalReader;
  files: ReturnType<typeof useConversationAttachments>;
  disabled: boolean;
}) {
  const { t } = useI18n();
  return (
    <>
      {files.rows.map((row) => (
        <AgentTransferRow
          key={row.id}
          conversation
          reader={reader}
          row={row}
          disabled={disabled}
          retry={() => files.retry(row.id)}
          remove={() => files.remove(row.id)}
        />
      ))}
      {files.restored.map((file) => (
        <article
          data-theme-part="chip"
          key={file.path}
          className="max-w-full min-w-0 space-y-2 rounded border p-3"
        >
          <AttachmentName name={file.filename} />
          <p role="status">{t.inputBox.agentFile.saved}</p>
          <Button
            type="button"
            variant="outline"
            aria-label={t.composer.remove(file.filename)}
            data-remove-attachment=""
            onClick={() => files.removeRestored(file.path)}
          >
            {t.agentInstances.remove}
          </Button>
        </article>
      ))}
    </>
  );
}
