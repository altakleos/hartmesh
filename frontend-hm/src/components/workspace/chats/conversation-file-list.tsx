import { ChevronRight, Download } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useThread } from "@/components/workspace/messages/context";
import { urlOfArtifact } from "@/core/artifacts/utils";
import { useI18n } from "@/core/i18n/hooks";
import {
  getFileExtensionDisplayName,
  getFileIcon,
  getFileName,
} from "@/core/utils/files";

import { ConversationActionRow } from "./conversation-action-row";

export function ConversationFileList({
  files,
  threadId,
  preview,
}: {
  files: string[];
  threadId: string;
  preview: (file: string) => void;
}) {
  const { t } = useI18n();
  const { isMock } = useThread();
  if (!files.length)
    return (
      <p className="text-muted-foreground text-sm">{t.chatHeader.noFiles}</p>
    );

  return (
    <ul className="grid gap-2">
      {files.map((file) => {
        const name = getFileName(file);
        return (
          <li
            key={file}
            className="border-border flex items-stretch rounded-lg border"
          >
            <div className="min-w-0 flex-1">
              <ConversationActionRow
                icon={getFileIcon(file, "size-5")}
                detail={getFileExtensionDisplayName(file)}
                onClick={() => preview(file)}
              >
                <span className="font-medium">{name}</span>
                <ChevronRight
                  aria-hidden
                  className="text-muted-foreground ml-1 inline size-3"
                />
              </ConversationActionRow>
            </div>
            <Button
              variant="ghost"
              size="icon"
              className="h-auto self-stretch rounded-l-none border-l"
              asChild
            >
              <a
                href={urlOfArtifact({
                  filepath: file,
                  threadId,
                  download: true,
                  isMock,
                })}
                aria-label={t.chatHeader.downloadFile(name)}
                title={t.chatHeader.downloadFile(name)}
                download
              >
                <Download />
              </a>
            </Button>
          </li>
        );
      })}
    </ul>
  );
}
