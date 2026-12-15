import { FolderIcon } from "lucide-react";

import { useFeatures } from "@/core/features";
import { browserOperations } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";

import { ConversationActionRow } from "./conversation-action-row";

export function PersonalAttachmentAction({
  disabled,
  open,
}: {
  disabled?: boolean;
  open: () => void;
}) {
  const { t } = useI18n();
  const personal = useFeatures(
    (features) =>
      browserOperations(features)?.personal?.includes("select") === true ||
      features.file_browser?.storage_mode === "unavailable",
  );
  if (!personal.data) return null;
  return (
    <ConversationActionRow
      icon={<FolderIcon />}
      disabled={disabled}
      onClick={open}
    >
      {t.inputBox.conversationFile.mine}
    </ConversationActionRow>
  );
}
