import { MicIcon, PaperclipIcon, PencilIcon } from "lucide-react";

import { useI18n } from "@/core/i18n/hooks";

import { ConversationActionRow } from "../chats/conversation-action-row";

export const ROW_CLASS =
  "bg-surface border-input [&>svg]:text-primary [&>svg]:bg-primary/10 rounded-[var(--card-radius)] border px-3 py-3 font-semibold [&_span>span]:font-normal [&>svg]:size-9 [&>svg]:rounded-lg [&>svg]:p-2";

/** With large text on a small phone the words take the pictures' room. */
export const NARROW_ROW = "@max-[16rem]:[&>[aria-hidden]]:hidden";

/** The three fixed rows of a new person's first chat. */
export function ReleasedRows({
  attachDisabled,
  onAttach,
  voice,
  typeDisabled,
  onType,
}: {
  attachDisabled: boolean;
  onAttach: (row: HTMLElement) => void;
  /** Absent where nothing can be dictated. */
  voice?: { disabled: boolean; onClick: () => void };
  typeDisabled: boolean;
  onType: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="mt-3 grid gap-2" data-testid="new-chat-starters">
      <ConversationActionRow
        data-theme-part="card"
        className={ROW_CLASS}
        icon={<PaperclipIcon data-theme-part="tile" />}
        detail={t.newChat.attachDetail}
        disabled={attachDisabled}
        onClick={(event) => onAttach(event.currentTarget)}
      >
        {t.newChat.attach}
      </ConversationActionRow>
      {voice && (
        <ConversationActionRow
          data-theme-part="card"
          className={ROW_CLASS}
          icon={<MicIcon data-theme-part="tile" />}
          detail={t.newChat.voiceDetail}
          disabled={voice.disabled}
          onClick={voice.onClick}
        >
          {t.newChat.voice}
        </ConversationActionRow>
      )}
      <ConversationActionRow
        data-theme-part="card"
        className={ROW_CLASS}
        icon={<PencilIcon data-theme-part="tile" />}
        detail={t.newChat.typeDetail}
        disabled={typeDisabled}
        onClick={onType}
      >
        {t.newChat.type}
      </ConversationActionRow>
    </div>
  );
}
