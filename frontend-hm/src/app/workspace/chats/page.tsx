"use client";

import { useQueryClient } from "@tanstack/react-query";
import { PencilIcon, SearchIcon } from "lucide-react";
import Link from "next/link";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SidebarTrigger } from "@/components/ui/sidebar";
import {
  ChatListNavigation,
  useChatListNavigation,
} from "@/components/workspace/chat-list-navigation";
import { ChatOptionsDialog } from "@/components/workspace/chat-options-dialog";
import {
  ChatListLoading,
  ChatListNoMatch,
  ConversationLink,
  type ChatListEntry,
  type OpenChatOptions,
} from "@/components/workspace/conversation-link";
import { VirtualThreadList } from "@/components/workspace/thread-list-virtualizer";
import { WorkspaceContainer } from "@/components/workspace/workspace-container";
import { useAuth } from "@/core/auth/AuthProvider";
import { useDocumentTitle, useFeatures } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useChatDestinations } from "@/core/scheduled-tasks/chat-destinations";
import { useOwnSnapshots, useSharing } from "@/core/shared-conversations/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import {
  useInfiniteThreads,
  recentThreadsQueryKey,
} from "@/core/threads/hooks";
import { useRecentChatReadStatus } from "@/core/threads/recent-read-status";
import {
  buildThreadListModel,
  startedBySchedule,
} from "@/core/threads/thread-list-model";
import {
  channelSourceOfThread,
  pathOfThread,
  isThreadPinned,
  titleOfThread,
} from "@/core/threads/utils";

const loadOptions = () =>
  import("@/components/workspace/chat-list-options").then(
    ({ ChatOptionsContent }) => ChatOptionsContent,
  );

const ConversationTitleResults = lazy(() =>
  import("@/components/workspace/conversation-title-results").then(
    (module) => ({
      default: module.ConversationTitleResults,
    }),
  ),
);

const ConversationMessageResults = lazy(() =>
  import("@/components/workspace/conversation-message-results").then(
    (module) => ({
      default: module.ConversationMessageResults,
    }),
  ),
);

export default function ChatsPage() {
  const { user } = useAuth();
  if (isStaticWebsiteOnly()) return <ChatList messageSearch={false} />;
  return <LiveChatList key={JSON.stringify([user?.id, user?.system_role])} />;
}

function LiveChatList() {
  const destinations = useChatDestinations();
  const feature = useFeatures((data) => data.message_search === true);
  return (
    <ChatList
      destinations={destinations.counts}
      messageSearch={feature.data === true && !feature.isError}
    />
  );
}

function ChatList({
  messageSearch,
  destinations,
}: {
  messageSearch: boolean;
  destinations?: ReadonlyMap<string, number>;
}) {
  const { t } = useI18n();
  const {
    data: infiniteThreads,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isPending,
    isFetchNextPageError,
    isError,
    refetch,
  } = useInfiniteThreads();
  const threadListModel = useMemo(
    () => buildThreadListModel(infiniteThreads?.pages ?? []),
    [infiniteThreads?.pages],
  );
  const { threads } = threadListModel;
  const hasNoChats = !isPending && !isError && threads.length === 0;
  const { search, setSearch, navigation, scrollArea, readSizes, initialSizes } =
    useChatListNavigation();
  const client = useQueryClient();
  const first = useRecentChatReadStatus();
  const older = useRecentChatReadStatus(true);
  const moreFailed = older.readFailed || isFetchNextPageError;
  async function retry(append: boolean) {
    await client.cancelQueries({
      queryKey: recentThreadsQueryKey,
      exact: true,
    });
    if (append) {
      older.setFailed(false);
      await fetchNextPage();
    } else {
      first.setFailed(false);
      await refetch();
    }
  }
  const query = search.trim();
  const [unavailableQuery, setUnavailableQuery] = useState<string | null>(null);
  const retireMessageResults = useCallback(
    () => setUnavailableQuery(query),
    [query],
  );
  const showMessages = messageSearch && unavailableQuery !== query;
  const [emptyMessages, setEmptyMessages] = useState<string | null>(null);
  const onEmpty = useCallback(
    (empty: boolean) => setEmptyMessages(empty ? query : null),
    [query],
  );
  const isSearching = query.length > 0;
  const staticDemo = isStaticWebsiteOnly();
  const sharing = useSharing();
  const snapshots = useOwnSnapshots(
    !staticDemo && sharing.can("read"),
    sharing.scope,
  ).query;
  const sharedChatIds = useMemo(
    () =>
      new Set(
        snapshots.isSuccess
          ? snapshots.data.conversations.map((snapshot) => snapshot.thread_id)
          : [],
      ),
    [snapshots.data, snapshots.isSuccess],
  );
  // Start with the list. Rendering a Suspense fallback on the press delays
  // the dialog and its history entry even when the script is cached.
  const opener = useRef<HTMLButtonElement>(null);
  const options = useRef<ReturnType<typeof loadOptions> | null>(null);
  const [selected, setSelected] = useState<ChatListEntry | null>(null);
  const [Content, setContent] = useState<Awaited<
    ReturnType<typeof loadOptions>
  > | null>(null);
  const request = useRef<ChatListEntry | null>(null);
  const closeOptions = () => {
    request.current = null;
    setSelected(null);
  };
  const prepareOptions = useCallback(() => {
    if (options.current) return;
    const pending = loadOptions();
    options.current = pending;
    void pending.then(
      (body) => setContent(() => body),
      () => {
        options.current = null;
        if (!request.current) return;
        closeOptions();
        toast.error(t.chats.optionsFailed);
      },
    );
  }, [t.chats.optionsFailed]);

  useEffect(() => {
    if (staticDemo) return;
    prepareOptions();
  }, [staticDemo, prepareOptions]);
  const heading = useRef<HTMLHeadingElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const nextRow = useRef<HTMLAnchorElement | null>(null);
  const waitingForRow = useRef<MutationObserver | null>(null);
  useEffect(
    () => () => {
      request.current = null;
      waitingForRow.current?.disconnect();
    },
    [],
  );
  const openOptions: OpenChatOptions = (entry, control) => {
    waitingForRow.current?.disconnect();
    opener.current = control;
    const row = control.closest("[data-chat-list-row]");
    nextRow.current =
      row?.nextElementSibling?.querySelector<HTMLAnchorElement>(
        "[data-chat-row-link]",
      ) ??
      row?.previousElementSibling?.querySelector<HTMLAnchorElement>(
        "[data-chat-row-link]",
      ) ??
      null;
    request.current = entry;
    setSelected(entry);
    prepareOptions();
  };
  const focusAfterDelete = () => {
    const candidate = nextRow.current;
    if (candidate?.isConnected) {
      candidate.focus({ preventScroll: true });
      return;
    }
    heading.current?.focus({ preventScroll: true });
    const list = heading.current?.closest("main");
    if (!candidate || !list) return;
    const href = candidate.getAttribute("href");
    // A search refresh can replace every result after the remote delete.
    const focusNext = () => {
      if (document.activeElement !== heading.current) {
        waitingForRow.current?.disconnect();
        return;
      }
      const link = Array.from(
        list.querySelectorAll<HTMLAnchorElement>("[data-chat-row-link]"),
      ).find((row) => row.getAttribute("href") === href);
      if (link) {
        link.focus({ preventScroll: true });
        waitingForRow.current?.disconnect();
      }
    };
    waitingForRow.current = new MutationObserver(focusNext);
    waitingForRow.current.observe(list, { childList: true, subtree: true });
    focusNext();
  };
  const clearSearch = () => {
    setSearch("");
    setUnavailableQuery(null);
    searchInput.current?.focus({ preventScroll: true });
  };

  useDocumentTitle(t.pages.chats, t.pages.appName);

  const listedThreads = useMemo(
    () =>
      staticDemo && query
        ? threads.filter((thread) =>
            titleOfThread(thread).toLowerCase().includes(query.toLowerCase()),
          )
        : threads,
    [threads, query, staticDemo],
  );

  const titleSection = useRef<HTMLElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = sentinelRef.current;
    if (!element || !hasNextPage || isSearching || moreFailed) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting && hasNextPage && !isFetchingNextPage)
          void fetchNextPage();
      },
      { rootMargin: "200px 0px 200px 0px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isSearching,
    moreFailed,
    listedThreads.length,
  ]);

  const newChat = (
    <Link href="/workspace/chats/new" prefetch={false}>
      <PencilIcon aria-hidden />
      {t.pages.newChat}
    </Link>
  );

  return (
    <WorkspaceContainer className="h-full min-h-0">
      <header
        data-theme-part="bar"
        className="flex min-h-14 shrink-0 items-center justify-between gap-2 border-b px-2 sm:px-4"
      >
        <div className="flex min-w-0 items-center gap-2">
          <SidebarTrigger />
          <h1 className="font-bold" tabIndex={-1} ref={heading}>
            {t.pages.chats}
          </h1>
        </div>
        <Button
          asChild
          variant="outline"
          className="hidden min-[1024px]:inline-flex"
        >
          {newChat}
        </Button>
      </header>
      <ChatListNavigation.Provider value={navigation}>
        <ScrollArea ref={scrollArea} className="min-h-0 flex-1">
          <div className="mx-auto w-full max-w-[44rem] min-w-0 px-4 pt-[26px] pb-4 [contain:inline-size] min-[1024px]:pt-[34px]">
            {(!hasNoChats || isSearching) && (
              <div className="relative mb-1">
                <SearchIcon
                  className="text-muted-foreground pointer-events-none absolute inset-y-0 left-3 z-10 my-auto size-4"
                  aria-hidden
                />
                <Input
                  ref={searchInput}
                  type="search"
                  className="control-target w-full pl-9 text-base"
                  aria-label={t.chats.searchChats}
                  placeholder={t.chats.searchChats}
                  maxLength={256}
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    if (event.target.value.trim() !== query)
                      setEmptyMessages(null);
                    setUnavailableQuery(null);
                  }}
                />
              </div>
            )}
            {isSearching && !staticDemo ? (
              <>
                <section
                  ref={titleSection}
                  aria-label={showMessages ? t.chats.conversations : undefined}
                >
                  {showMessages && (
                    <h2 className="py-3 text-sm font-medium">
                      {t.chats.conversations}
                    </h2>
                  )}
                  <Suspense fallback={<ChatListLoading />}>
                    <ConversationTitleResults
                      key={query}
                      query={query}
                      showEmpty={!showMessages || emptyMessages === query}
                      knownThreads={threadListModel.byId}
                      sharedChatIds={sharedChatIds}
                      clearSearch={clearSearch}
                      onOptions={openOptions}
                    />
                  </Suspense>
                </section>
                {showMessages && (
                  <Suspense fallback={<ChatListLoading />}>
                    <ConversationMessageResults
                      key={query}
                      query={query}
                      onEmpty={onEmpty}
                      onUnavailable={retireMessageResults}
                      precedingSection={titleSection}
                    />
                  </Suspense>
                )}
              </>
            ) : (first.readFailed || isError) && !listedThreads.length ? (
              <div role="status" className="space-y-3 py-5">
                <p>{t.chats.loadFailed}</p>
                <Button variant="outline" onClick={() => void retry(false)}>
                  {t.chats.retrySearch}
                </Button>
              </div>
            ) : isPending ? (
              <ChatListLoading />
            ) : !listedThreads.length ? (
              isSearching ? (
                <ChatListNoMatch query={query} clear={clearSearch} />
              ) : (
                <div className="space-y-3 pt-5">
                  <p className="text-lg font-bold">{t.chats.emptyTitle}</p>
                  <p className="text-muted-foreground wrap-anywhere">
                    {t.chats.emptyHint(t.pages.appName)}
                  </p>
                  <Button asChild>{newChat}</Button>
                </div>
              )
            ) : (
              <div className="border-t">
                <VirtualThreadList
                  key={initialSizes ? "restored" : "start"}
                  readSizes={readSizes}
                  initialSizes={initialSizes}
                  estimateSize={61}
                  items={listedThreads}
                  listLabel={t.pages.chats}
                  scrollParentSelector='[data-slot="scroll-area-viewport"]'
                  renderItem={(thread, _, layout) => (
                    <ConversationLink
                      key={thread.thread_id}
                      layout={layout}
                      onOptions={staticDemo ? undefined : openOptions}
                      entry={{
                        id: thread.thread_id,
                        pinned: isThreadPinned(thread),
                        href: pathOfThread(thread),
                        title: titleOfThread(thread),
                        updatedAt: thread.updated_at,
                        source: channelSourceOfThread(thread),
                        hasSharedCopy: sharedChatIds.has(thread.thread_id),
                        taskNote: query
                          ? undefined
                          : startedBySchedule(thread)
                            ? t.chats.scheduledStart
                            : destinations?.has(thread.thread_id)
                              ? t.chats.scheduledAnswers
                              : undefined,
                      }}
                    />
                  )}
                />
              </div>
            )}
            {hasNextPage && !isSearching && moreFailed && (
              <div role="status" className="space-y-3 py-4">
                <p>{t.chats.loadFailed}</p>
                <Button variant="outline" onClick={() => void retry(true)}>
                  {t.chats.retrySearch}
                </Button>
              </div>
            )}
            {!isSearching && !moreFailed && isFetchingNextPage && (
              <p role="status" className="py-4">
                {t.chats.loadingMore}
              </p>
            )}
            {hasNextPage && !isSearching && !moreFailed && (
              <div
                ref={sentinelRef}
                aria-hidden
                className="h-px w-full"
                data-testid="chats-page-sentinel"
              />
            )}
          </div>
        </ScrollArea>
      </ChatListNavigation.Provider>
      {selected && (
        <ChatOptionsDialog
          Content={Content}
          entry={{
            ...selected,
            hasSharedCopy: sharedChatIds.has(selected.id),
          }}
          opener={opener}
          close={closeOptions}
          focusAfterDelete={focusAfterDelete}
        />
      )}
    </WorkspaceContainer>
  );
}
