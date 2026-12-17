"use client";

import { ClockIcon, EllipsisIcon, Pin } from "lucide-react";
import Link from "next/link";
import { useContext, type ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";
import type { ChannelThreadSource } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

import { ChatListNavigation } from "./chat-list-navigation";

export type ChatListEntry = {
  id: string;
  title: string;
  href: string;
  updatedAt?: string;
  source: ChannelThreadSource | null;
  hasSharedCopy?: boolean;
  taskNote?: string;
  pinned?: boolean;
};

export type OpenChatOptions = (
  entry: ChatListEntry,
  opener: HTMLButtonElement,
) => void;

function dayOf(
  updatedAt: string,
  locale: string,
  today: string,
  yesterday: string,
) {
  const date = new Date(updatedAt);
  if (!Number.isFinite(date.getTime())) return "";
  const now = new Date();
  const prior = new Date(now);
  prior.setDate(prior.getDate() - 1);
  if (date.toDateString() === now.toDateString()) return today;
  if (date.toDateString() === prior.toDateString()) return yesterday;
  return new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
    ...(date.getFullYear() !== now.getFullYear() && { year: "numeric" }),
  }).format(date);
}

export function ConversationLink({
  entry,
  layout,
  onOptions,
}: {
  entry: ChatListEntry;
  layout?: ComponentProps<"li">;
  onOptions?: OpenChatOptions;
}) {
  const { remember } = useContext(ChatListNavigation);
  const { t, locale } = useI18n();
  const day = entry.updatedAt
    ? dayOf(entry.updatedAt, locale, t.chats.today, t.chats.yesterday)
    : "";
  const details = [
    day,
    entry.source?.label,
    entry.hasSharedCopy && t.chats.sharedWithEveryone,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <li
      {...layout}
      className={cn("flex min-w-0 items-center border-b", layout?.className)}
      data-chat-list-row
    >
      <Link
        href={entry.href}
        prefetch={false}
        className="control-target hover:bg-muted/45 min-w-0 flex-1 rounded-sm px-1 py-2.5"
        data-chat-row-link
        data-list-target={entry.id}
        onNavigate={() => remember(entry.id)}
      >
        <span className="block leading-5 font-bold wrap-anywhere">
          {entry.pinned && (
            <>
              <Pin
                aria-hidden
                className="text-muted-foreground mr-1 inline-block size-3.5"
              />
              <span className="sr-only">{t.chats.pinnedChat} </span>
            </>
          )}
          {entry.title}
        </span>
        {details && (
          <span className="text-muted-foreground block text-sm">{details}</span>
        )}
        {entry.taskNote && (
          <span className="text-muted-foreground flex items-start gap-1 text-sm">
            <ClockIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
            {entry.taskNote}
          </span>
        )}
      </Link>
      {onOptions && (
        <Button
          variant="ghost"
          size="icon"
          className="size-11 shrink-0"
          aria-label={t.chats.moreForChat(entry.title)}
          aria-haspopup="dialog"
          onClick={(event) => onOptions(entry, event.currentTarget)}
        >
          <EllipsisIcon aria-hidden />
        </Button>
      )}
    </li>
  );
}

export function ChatListLoading() {
  const { t } = useI18n();
  return (
    <div role="status" aria-label={t.common.loading} className="space-y-3 py-3">
      {Array.from({ length: 6 }, (_, index) => (
        <div className="bg-muted h-11 rounded-md" key={index} aria-hidden />
      ))}
    </div>
  );
}

export function ChatListNoMatch({
  query,
  clear,
}: {
  query: string;
  clear: () => void;
}) {
  const { t } = useI18n();
  return (
    <div role="status" className="space-y-3 pt-7 pb-5">
      <p className="wrap-anywhere">{t.chats.noMatchingTitle(query)}</p>
      <Button variant="outline" onClick={clear}>
        {t.chats.clearSearch}
      </Button>
    </div>
  );
}
