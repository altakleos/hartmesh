"use client";

import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import {
  ChatListLoading,
  ChatListNoMatch,
  ConversationLink,
  type OpenChatOptions,
} from "@/components/workspace/conversation-link";
import { VirtualThreadList } from "@/components/workspace/thread-list-virtualizer";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import {
  searchWorkspace,
  useSearchReady,
  SearchReadError,
} from "@/core/threads/conversation-search";
import type { AgentThread } from "@/core/threads/types";
import {
  channelSourceForProvider,
  channelSourceOfThread,
  pathOfThread,
  isThreadPinned,
} from "@/core/threads/utils";

import { useSearchDepth } from "./chat-list-navigation";

const titlePage = z.object({
  items: z.array(
    z.object({
      type: z.literal("thread"),
      thread_id: z.string(),
      title: z.string(),
      agent_name: z.string().nullable(),
      channel_provider: z.string().nullish(),
      updated_at: z.string(),
    }),
  ),
  cursor: z.string().nullable(),
});

export type TitlePage = z.infer<typeof titlePage>;

export function ConversationTitleResults({
  query,
  knownThreads,
  sharedChatIds,
  clearSearch,
  showEmpty,
  onOptions,
}: {
  query: string;
  knownThreads: ReadonlyMap<string, AgentThread>;
  sharedChatIds?: ReadonlySet<string>;
  showEmpty: boolean;
  clearSearch: () => void;
  onOptions: OpenChatOptions;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  // The page keys this component by input. Retiring it cancels both this delay
  // and the query observer's request, including an outstanding next page.
  const ready = useSearchReady();
  const client = useQueryClient();
  const queryKey = [
    "workspace-search",
    "titles",
    user?.id,
    user?.system_role,
    query,
  ];
  const search = useInfiniteQuery({
    queryKey,
    enabled: ready,
    gcTime: 0,
    retry: false,
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }) =>
      titlePage.parse(
        await searchWorkspace(query, "thread", pageParam, signal),
      ),
    getNextPageParam: (last, _pages, _previous, used) =>
      last.cursor && !used.includes(last.cursor) ? last.cursor : undefined,
  });
  const { measurements, replaying } = useSearchDepth("titles", search);
  const pageUnavailable =
    search.isFetchNextPageError &&
    ((search.error instanceof SearchReadError && search.error.status >= 500) ||
      search.error instanceof TypeError);
  if (search.isError && !pageUnavailable) {
    return (
      <div role="status" className="space-y-2 p-4">
        <p className="text-sm">{t.chats.searchFailed}</p>
        <Button
          variant="outline"
          onClick={() => void client.resetQueries({ queryKey, exact: true })}
        >
          {t.chats.retrySearch}
        </Button>
      </div>
    );
  }
  if (!ready || search.isPending || replaying) return <ChatListLoading />;
  const hits = [
    ...new Map(
      (search.data?.pages ?? []).flatMap((page) =>
        page.items.map((item) => [item.thread_id, item] as const),
      ),
    ).values(),
  ];
  return (
    <>
      <VirtualThreadList
        {...measurements}
        estimateSize={62}
        listLabel={t.pages.chats}
        items={hits}
        scrollParentSelector='[data-slot="scroll-area-viewport"]'
        renderItem={(hit, _, layout) => {
          // Older Gateways omit the badge field. Only their hits may use the
          // chat list as a fallback; an explicit null clears a previous badge.
          const known = knownThreads.get(hit.thread_id);
          return (
            <ConversationLink
              key={hit.thread_id}
              layout={layout}
              onOptions={onOptions}
              entry={{
                id: hit.thread_id,
                pinned: !!known && isThreadPinned(known),
                href: pathOfThread(hit.thread_id, {
                  agent_name: hit.agent_name ?? undefined,
                }),
                title: hit.title,
                updatedAt: hit.updated_at,
                hasSharedCopy: sharedChatIds?.has(hit.thread_id),
                source:
                  known && hit.channel_provider === undefined
                    ? channelSourceOfThread(known)
                    : channelSourceForProvider(hit.channel_provider),
              }}
            />
          );
        }}
      />
      {showEmpty && !hits.length && !search.hasNextPage && (
        <ChatListNoMatch query={query} clear={clearSearch} />
      )}
      {pageUnavailable && (
        <p role="status" className="text-muted-foreground px-4">
          {t.chats.moreResultsFailed}
        </p>
      )}
      {search.hasNextPage && (
        <div className="flex justify-center p-4">
          <Button
            variant="outline"
            disabled={search.isFetching}
            onClick={() => void search.fetchNextPage()}
          >
            {search.isFetchingNextPage
              ? t.chats.loadingMore
              : pageUnavailable
                ? t.chats.retrySearch
                : t.chats.moreResults}
          </Button>
        </div>
      )}
    </>
  );
}
