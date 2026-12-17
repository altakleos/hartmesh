"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronLeftIcon, UsersIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useContext, useLayoutEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { FilesTabs } from "@/components/workspace/file-browser/workspace-files-list";
import { usePersonNames } from "@/components/workspace/person-name";
import { useSnapshotCopy } from "@/components/workspace/shared-conversations/copy";
import { SharedConversationRows } from "@/components/workspace/shared-conversations/group";
import {
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { useDocumentTitle } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import {
  useRetainedSharedFiles,
  useSharing,
  useSnapshotList,
} from "@/core/shared-conversations/hooks";

import { ListPosition } from "./position";

export default function SharedConversationsPage() {
  const { locale, t } = useI18n();
  const router = useRouter();
  const words = workspaceFilesTranslations(locale);
  const copy = useSnapshotCopy();
  const access = useSharing();
  const canRead = access.can("read");
  const listing = useSnapshotList(canRead, access.scope);
  const retained = useRetainedSharedFiles(access.scope);
  const names = usePersonNames(
    [...(retained ?? []), ...(listing.data?.conversations ?? [])].flatMap(
      (entry) => (entry.publisher_id ? [entry.publisher_id] : []),
    ),
    true,
  );
  const client = useQueryClient();
  const heading = useRef<HTMLHeadingElement>(null);
  const position = useContext(ListPosition);

  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);
  useLayoutEffect(() => {
    if (!canRead || !listing.isSuccess || listing.isFetching) return;
    const key = ["removed-snapshot", access.scope];
    const removed = client.getQueryData<{ index: number }>(key);
    const previous = position?.current;
    if (position) position.current = null;
    if (!removed && previous?.scope !== access.scope) return;
    const links =
      heading.current?.parentElement?.querySelectorAll<HTMLElement>(
        "a[data-snapshot]",
      );
    if (!removed && previous) {
      const row = Array.from(links ?? []).find(
        (link) => link.dataset.snapshot === previous.id,
      );
      if (row && heading.current?.parentElement) {
        heading.current.parentElement.scrollTop = previous.scroll;
        row.focus({ preventScroll: true });
        row.scrollIntoView({ block: "nearest" });
      }
      return;
    }
    (
      (removed
        ? links?.[Math.min(removed.index, links.length - 1)]
        : undefined) ?? heading.current
    )?.focus();
    client.removeQueries({ queryKey: key, exact: true });
  }, [
    client,
    access.scope,
    listing.isSuccess,
    listing.isFetching,
    position,
    canRead,
  ]);
  useDocumentTitle(words.sharedConversations, t.pages.appName);

  return (
    <WorkspaceContainer className="h-full min-h-0 max-md:[--control-target-size:44px]">
      <WorkspaceHeader
        backLink={
          <Link
            href="/workspace/files?tab=shared"
            aria-label={words.backTo(words.company)}
            className="control-target inline-flex min-w-0 items-center gap-1 px-2 text-sm font-semibold wrap-anywhere"
          >
            <ChevronLeftIcon aria-hidden className="size-4 shrink-0" />
            {words.company}
          </Link>
        }
      />
      <div className="mx-auto flex min-h-0 w-full max-w-[672px] flex-1 flex-col">
        <FilesTabs
          place="shared"
          navigateFromList={(href) => router.push(href)}
        />
        <div
          role="tabpanel"
          id="files-place"
          aria-labelledby="files-tab-shared"
          className="min-h-0 overflow-y-auto overscroll-contain px-4 pt-6 pb-4 sm:px-6"
        >
          <h1
            ref={heading}
            data-shared-conversations-heading
            tabIndex={-1}
            className="text-2xl font-semibold wrap-anywhere"
          >
            {words.sharedConversations}
          </h1>
          <p className="text-muted-foreground flex items-start gap-2 py-3 text-sm">
            <UsersIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
            {words.sharedConversationDescription}
          </p>
          {!!retained?.length && (
            <StatusBlock
              className="mb-3"
              kind="kept"
              role="status"
              title={copy.retained}
            >
              <ul className="mt-1 list-disc ps-4">
                {retained.map((file) => (
                  <li key={file.path}>
                    {file.path}
                    {!!file.publisher_id &&
                      ` · ${words.sharedBy(names.get(file.publisher_id) ?? "…")}`}
                  </li>
                ))}
              </ul>
            </StatusBlock>
          )}
          {!access.settled || (canRead && listing.isPending) ? (
            <div
              role="status"
              aria-label={t.common.loading}
              className="divide-y border-y"
            >
              {Array.from({ length: 6 }, (_, index) => (
                <div
                  key={index}
                  aria-hidden
                  className="flex min-h-15 items-center gap-3 px-1"
                >
                  <span className="bg-muted size-9 rounded-lg" />
                  <span className="bg-muted h-4 w-3/5 rounded-sm" />
                </div>
              ))}
            </div>
          ) : !canRead || listing.isError ? (
            <StatusBlock
              kind="failed"
              role="alert"
              title={words.sharedConversationListFailed}
              action={
                (canRead || access.failed) && (
                  <Button
                    variant="outline"
                    onClick={() =>
                      void (canRead ? listing.refetch() : access.refresh())
                    }
                  >
                    {words.tryAgain}
                  </Button>
                )
              }
            />
          ) : listing.data?.conversations.length ? (
            <>
              <SharedConversationRows
                onVisit={(id, index) => {
                  if (position)
                    position.current = {
                      id,
                      scope: access.scope,
                      scroll: heading.current?.parentElement?.scrollTop ?? 0,
                    };
                  client.setQueryData(
                    ["snapshot-position", access.scope, id],
                    index,
                  );
                }}
                rows={listing.data.conversations}
                publisherNames={names}
              />
              {listing.data.truncated && (
                <p role="status" className="text-muted-foreground py-2 text-sm">
                  {copy.partial}
                </p>
              )}
              {listing.hasNextPage && (
                <Button
                  variant="outline"
                  disabled={listing.isFetchingNextPage}
                  onClick={() => void listing.fetchNextPage()}
                >
                  {copy.more}
                </Button>
              )}
            </>
          ) : (
            <div className="space-y-2 rounded-lg border p-4">
              <p className="font-semibold">{words.sharedConversationsEmpty}</p>
              <p>{words.sharedConversationsEmptyHint}</p>
            </div>
          )}
        </div>
      </div>
    </WorkspaceContainer>
  );
}
