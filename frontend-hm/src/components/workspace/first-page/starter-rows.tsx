import {
  ChevronRightIcon,
  FileTextIcon,
  MessageCircleIcon,
  MicIcon,
  PaperclipIcon,
  SmartphoneIcon,
} from "lucide-react";
import type { ReactNode } from "react";

import {
  wordsIn,
  type ChatApp,
  type FirstPageRow,
} from "@/core/first-page/rows";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { ConversationActionRow } from "../chats/conversation-action-row";
import { SERVICE_GLYPHS } from "../connections/parts";

import { NARROW_ROW, ROW_CLASS } from "./released-rows";

const KINDS = {
  ask: MessageCircleIcon,
  attach: PaperclipIcon,
  speak: MicIcon,
  write: FileTextIcon,
  chat_app: SmartphoneIcon,
};

/** The rows the product pack, the customer or the product gives a new chat. */
export function StarterRows({
  rows,
  apps,
  disabled,
  canAttach,
  onPick,
  above,
  below,
}: {
  /** Rows of people and of the company, around the list's. */
  above?: ReactNode;
  below?: ReactNode;
  rows: readonly FirstPageRow[];
  apps: readonly ChatApp[];
  disabled: boolean;
  canAttach: boolean;
  onPick: (row: FirstPageRow, element: HTMLElement) => void;
}) {
  const { locale, t } = useI18n();
  const product = t.pages.appName;
  const chatWords = () => {
    const [first, second] = apps.map((app) => app.name);
    if (apps.length === 1)
      return [t.newChat.useApp(product, first!), t.newChat.useAppDetail];
    return [
      t.newChat.useChatApp(product),
      apps.length > 3
        ? t.newChat.appsAndMore(first!, second!, apps.length)
        : t.newChat.appsEither(apps.map((app) => app.name)),
    ];
  };
  return (
    <div className="@container mt-3 grid gap-2" data-testid="new-chat-starters">
      {above}
      {rows.map((row) => {
        const Icon =
          (row.icon && Object.hasOwn(SERVICE_GLYPHS, row.icon)
            ? SERVICE_GLYPHS[row.icon as keyof typeof SERVICE_GLYPHS]
            : undefined) ?? KINDS[row.does];
        const [title, text] =
          row.does === "chat_app"
            ? chatWords()
            : [wordsIn(locale, row.title), wordsIn(locale, row.text)];
        return (
          <ConversationActionRow
            key={row.key}
            data-theme-part="card"
            className={cn(ROW_CLASS, NARROW_ROW)}
            icon={<Icon data-theme-part="tile" />}
            trailing={
              <ChevronRightIcon className="text-muted-foreground size-4" />
            }
            detail={text === "" ? undefined : text}
            disabled={row.does === "attach" ? !canAttach : disabled}
            onClick={(event) => onPick(row, event.currentTarget)}
          >
            {title}
          </ConversationActionRow>
        );
      })}
      {below}
    </div>
  );
}
