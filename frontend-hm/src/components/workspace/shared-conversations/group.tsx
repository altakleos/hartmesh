"use client";

import { ChevronRightIcon, MessageSquareIcon } from "lucide-react";
import Link from "next/link";

import { displayFileDay } from "@/components/workspace/file-browser/workspace-files-list";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import {
  sharedConversationsHref,
  snapshotHref,
} from "@/core/shared-conversations/api";
import type { SnapshotSummary } from "@/core/shared-conversations/protocol";

export function SharedConversationsShortcut({ count }: { count?: number }) {
  const { locale } = useI18n();
  const words = workspaceFilesTranslations(locale);

  return (
    <Link
      data-shared-conversations-shortcut
      href={sharedConversationsHref}
      onNavigate={() =>
        history.replaceState(
          { ...history.state, sharedConversationsReturnFocus: true },
          "",
        )
      }
      className="control-target hover:bg-accent flex min-w-0 items-center gap-3 border-t px-1 py-2 text-start"
    >
      <ConversationMark />
      <span className="min-w-0 flex-1 font-semibold wrap-anywhere">
        {words.sharedConversations}
        {count !== undefined && (
          <span className="text-muted-foreground block text-sm font-normal">
            {words.sharedConversationCount(count)}
          </span>
        )}
      </span>
      <ChevronRightIcon aria-hidden className="size-4 shrink-0" />
    </Link>
  );
}

function ConversationMark() {
  return (
    <span
      data-theme-part="tile"
      className="bg-accent text-primary grid size-9 shrink-0 place-items-center rounded-lg"
    >
      <MessageSquareIcon aria-hidden className="size-4" />
    </span>
  );
}

export function SharedConversationRows({
  rows,
  publisherNames,
  onVisit,
}: {
  onVisit?: (id: string, index: number) => void;
  rows: readonly SnapshotSummary[];
  publisherNames: ReadonlyMap<string, string | null>;
}) {
  const { locale, t } = useI18n();
  const words = workspaceFilesTranslations(locale);
  return (
    <ul className="divide-y border-y">
      {rows.map((row, index) => {
        const publisher = row.publisher_id
          ? (publisherNames.get(row.publisher_id) ?? "…")
          : t.people.unknown;
        const day = displayFileDay(new Date(row.published_at), locale, words);
        return (
          <li key={row.publication_id}>
            <Link
              data-snapshot={row.publication_id}
              onNavigate={() => onVisit?.(row.publication_id, index)}
              href={snapshotHref(row.publication_id)}
              className="control-target hover:bg-accent flex min-h-15 min-w-0 items-center gap-3 px-1 py-2 text-start"
            >
              <ConversationMark />
              <span className="min-w-0 wrap-anywhere">
                <span className="block font-semibold">
                  {row.title || t.pages.untitled}
                </span>
                <span
                  className="text-muted-foreground block text-sm"
                  aria-busy={publisher === "…"}
                >
                  {words.sharedBy(publisher)} · {day}
                </span>
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
