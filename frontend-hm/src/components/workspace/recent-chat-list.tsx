"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Download,
  FileJson,
  FileText,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Share2,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { RemoveConversationDialog } from "@/components/workspace/chats/remove-conversation";
import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { usePersonName } from "@/components/workspace/person-name";
import { useAuth } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import { useI18n } from "@/core/i18n/hooks";
import {
  exportThread,
  ThreadExportEmptyError,
  type ThreadExportFormat,
} from "@/core/threads/export";
import {
  recentThreadsQueryKey,
  useInfiniteThreads,
  usePinThread,
  useRenameThread,
} from "@/core/threads/hooks";
import { useRecentChatReadStatus } from "@/core/threads/recent-read-status";
import { flattenThreadBranches } from "@/core/threads/thread-branch-tree";
import { buildThreadListModel } from "@/core/threads/thread-list-model";
import type { AgentThread } from "@/core/threads/types";
import {
  channelSourceOfThread,
  isThreadPinned,
  pathOfThread,
  titleOfThread,
  type ChannelThreadSource,
} from "@/core/threads/utils";
import { env } from "@/env";
import { isIMEComposing } from "@/lib/ime";
import { cn } from "@/lib/utils";

import { ConversationExtensionActions } from "./conversation-extension-actions";
import { ThreadChannelIcon } from "./thread-channel-source";
import { useThreadDeleteDialog } from "./thread-delete-dialog";
import { VirtualThreadList } from "./thread-list-virtualizer";

function SynthRecentChatLink({
  synth,
  ownerId,
  chatTitle,
  channel,
  pin,
  children,
  ...props
}: ComponentProps<typeof Link> & {
  synth: NonNullable<AgentThread["agent_instance"]>;
  ownerId: string;
  chatTitle: string;
  channel: ChannelThreadSource | null;
  pin: ReactNode;
}) {
  const { t } = useI18n();
  const person = usePersonName(ownerId, true) ?? "…";
  const label = ownerId
    ? t.sidebar.colleagueSynthChat(chatTitle, synth.name, person)
    : t.sidebar.synthChat(chatTitle, synth.name);

  return (
    <Link {...props} aria-label={label}>
      {children}
      <AgentAvatar instance={synth} className="size-6 text-[9px]" />
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-start gap-1.5">
          {pin}
          <span className="line-clamp-2 min-w-0 flex-1 [overflow-wrap:anywhere]">
            {chatTitle}
          </span>
          <ThreadChannelIcon source={channel} className="mt-0.5" />
        </div>
        <div
          data-theme-name=""
          className="text-muted-foreground truncate text-xs"
        >
          {synth.name}
          {ownerId && ` · ${t.agentInstances.conversations.with(person)}`}
        </div>
      </div>
    </Link>
  );
}

export function RecentChatList() {
  const { t } = useI18n();
  const { user, connectionStatus } = useAuth();
  const queryClient = useQueryClient();
  const pathname = usePathname();
  const { isMobile } = useSidebar();
  const { thread_id: threadIdFromPath } = useParams<{
    thread_id: string;
    agent_name?: string;
  }>();
  const {
    data: infiniteThreads,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isPending,
    isError,
    failureCount,
    fetchStatus,
    refetch,
  } = useInfiniteThreads();
  const { readFailed, setFailed } = useRecentChatReadStatus();
  const [retrying, setRetrying] = useState(false);
  const showsFailure =
    readFailed ||
    failureCount > 0 ||
    fetchStatus === "paused" ||
    (!retrying && (isError || connectionStatus === "unreachable"));
  const showsLoading = !showsFailure && (isPending || retrying);

  async function retryRead() {
    setRetrying(true);
    try {
      await queryClient.cancelQueries({
        queryKey: recentThreadsQueryKey,
        exact: true,
      });
      setFailed(false);
      await refetch();
    } finally {
      setRetrying(false);
    }
  }
  const threadListModel = useMemo(
    () => buildThreadListModel(infiniteThreads?.pages ?? [], "recent"),
    [infiniteThreads?.pages],
  );
  const { threads } = threadListModel;
  const displayedThreads = useMemo(() => {
    if (
      !threadIdFromPath ||
      threadListModel.displayedThreads.some(
        (thread) => thread.thread_id === threadIdFromPath,
      )
    ) {
      return threadListModel.displayedThreads;
    }
    const activeThread = threadListModel.byId.get(threadIdFromPath);
    return activeThread
      ? [...threadListModel.displayedThreads, activeThread]
      : threadListModel.displayedThreads;
  }, [threadIdFromPath, threadListModel]);
  const branchList = useMemo(() => {
    const entries = flattenThreadBranches(displayedThreads);
    return {
      entriesById: new Map(
        entries.map((entry) => [entry.thread.thread_id, entry]),
      ),
      threads: entries.map((entry) => entry.thread),
    };
  }, [displayedThreads]);

  const sentinelRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = sentinelRef.current;
    if (!element || !hasNextPage || !threadListModel.canLoadMore) {
      return;
    }
    // A page of scheduled launches leaves no visible row to scroll past.
    // Continue even if the sentinel mounted before the menu became visible.
    if (!displayedThreads.length) {
      if (fetchStatus === "idle" && !isError && !isFetchingNextPage) {
        void fetchNextPage({ cancelRefetch: false });
      }
      return;
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting && hasNextPage && !isFetchingNextPage) {
          void fetchNextPage();
        }
      },
      { rootMargin: "120px 0px 120px 0px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    threadListModel.canLoadMore,
    displayedThreads.length,
    infiniteThreads?.pages.length,
    fetchStatus,
    isError,
  ]);

  const requestDelete = useThreadDeleteDialog();
  const router = useRouter();
  const [removing, setRemoving] = useState<{
    synth: { id: string; name: string };
    threadId: string;
    path: string;
  } | null>(null);
  const { mutate: renameThread } = useRenameThread();
  const { mutate: updatePinnedThread } = usePinThread();

  // Rename dialog state
  const [renameDialogOpen, setRenameDialogOpen] = useState(false);
  const [renameThreadId, setRenameThreadId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");

  const handleRenameClick = useCallback(
    (threadId: string, currentTitle: string) => {
      setRenameThreadId(threadId);
      setRenameValue(currentTitle);
      setRenameDialogOpen(true);
    },
    [],
  );

  const handleRenameSubmit = useCallback(() => {
    if (renameThreadId && renameValue.trim()) {
      renameThread(
        { threadId: renameThreadId, title: renameValue.trim() },
        {
          onSuccess: () => {
            setRenameDialogOpen(false);
            setRenameThreadId(null);
            setRenameValue("");
          },
          onError: (error) => {
            toast.error(
              error instanceof Error && error.message
                ? error.message
                : t.common.renameFailed,
            );
          },
        },
      );
    }
  }, [renameThread, renameThreadId, renameValue, t.common.renameFailed]);

  const handleTogglePin = useCallback(
    (thread: AgentThread) => {
      updatePinnedThread(
        {
          threadId: thread.thread_id,
          pinned: !isThreadPinned(thread),
        },
        {
          onError: (err) => {
            toast.error(
              err instanceof Error ? err.message : t.chats.pinChatFailed,
            );
          },
        },
      );
    },
    [t.chats.pinChatFailed, updatePinnedThread],
  );

  const handleShare = useCallback(
    async (thread: AgentThread) => {
      // The link points at this deployment, wherever it is served from.
      const shareUrl = `${window.location.origin}${pathOfThread(thread)}`;
      try {
        const didCopy = await writeTextToClipboard(shareUrl);
        if (!didCopy) {
          toast.error(t.clipboard.failedToCopyToClipboard);
          return;
        }

        toast.success(t.clipboard.linkCopied);
      } catch {
        toast.error(t.clipboard.failedToCopyToClipboard);
      }
    },
    [t],
  );

  const handleExport = useCallback(
    async (thread: AgentThread, format: ThreadExportFormat) => {
      try {
        await exportThread(thread.thread_id, format);
        toast.success(t.common.exportSuccess);
      } catch (error) {
        toast.error(
          error instanceof ThreadExportEmptyError
            ? t.conversation.noMessages
            : t.common.exportFailed,
        );
      }
    },
    [t],
  );

  const listLabel =
    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true"
      ? t.sidebar.recentChats
      : t.sidebar.demoChats;

  return (
    <>
      <SidebarGroup>
        <SidebarGroupLabel>{listLabel}</SidebarGroupLabel>
        <SidebarGroupContent className="group-data-[collapsible=icon]:pointer-events-none group-data-[collapsible=icon]:-mt-8 group-data-[collapsible=icon]:opacity-0">
          {showsLoading && (
            <p role="status" className="p-2 text-sm">
              {t.sidebar.recentLoading}
            </p>
          )}
          {showsFailure && (
            <div className="p-2">
              <p role="alert" className="text-sm">
                {t.sidebar.recentFailed}
              </p>
              <Button variant="outline" onClick={() => void retryRead()}>
                {t.sidebar.recentRetry}
              </Button>
            </div>
          )}
          {!showsLoading &&
            !showsFailure &&
            !hasNextPage &&
            branchList.threads.length === 0 && (
              <p className="text-muted-foreground p-2 text-sm">
                {t.sidebar.recentEmpty}
              </p>
            )}
          <div className="w-full min-w-0">
            {/* Keep pagination at the old list boundary when this switches to virtual rows. */}
            <div
              className="flex w-full flex-col gap-1"
              style={{ overflowAnchor: "none" }}
            >
              <VirtualThreadList
                estimateSize={isMobile ? 44 : 36}
                gap={4}
                items={branchList.threads}
                listLabel={listLabel}
                scrollParentSelector='[data-sidebar="content"]'
                renderItem={(thread, _index, layout) => {
                  const isActive = pathOfThread(thread) === pathname;
                  const channelSource = channelSourceOfThread(thread);
                  const pinned = isThreadPinned(thread);
                  const branchEntry = branchList.entriesById.get(
                    thread.thread_id,
                  );
                  const parentTitle = branchEntry?.parentThread
                    ? titleOfThread(branchEntry.parentThread)
                    : null;
                  const title = titleOfThread(thread);
                  const branchLabel = parentTitle
                    ? t.chats.branchLabel(title, parentTitle)
                    : undefined;
                  const hasMore =
                    !isMobile && env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true";
                  const linkProps = {
                    "aria-current": isActive ? ("page" as const) : undefined,
                    className:
                      "text-foreground data-[active=true]:border-primary data-[active=true]:bg-surface h-auto min-w-0 whitespace-normal data-[active=true]:border-l-2 [&>span:last-child]:text-clip [&>span:last-child]:whitespace-normal",
                    "data-branch-depth":
                      branchEntry && branchEntry.depth > 0
                        ? branchEntry.depth
                        : undefined,
                    "data-branch-parent-id":
                      branchEntry?.parentThread?.thread_id,
                    href: pathOfThread(thread),
                    title: branchLabel,
                  };
                  const branchStem = branchEntry && branchEntry.depth > 0 && (
                    <span
                      aria-hidden="true"
                      className="text-muted-foreground/70 shrink-0 font-mono text-[10px] leading-none"
                      data-testid="thread-branch-stem"
                      style={{
                        marginLeft: `${Math.min(branchEntry.depth - 1, 1) * 8}px`,
                      }}
                    >
                      {branchEntry.isLastSibling ? "└─" : "├─"}
                    </span>
                  );
                  const pin = pinned && (
                    <Pin
                      aria-hidden="true"
                      className="text-muted-foreground size-3.5 shrink-0"
                    />
                  );
                  return (
                    <SidebarMenuItem
                      key={thread.thread_id}
                      {...layout}
                      className={cn("group/side-menu-item", layout?.className)}
                    >
                      <SidebarMenuButton isActive={isActive} asChild>
                        {thread.agent_instance ? (
                          <SynthRecentChatLink
                            {...linkProps}
                            className={cn(
                              linkProps.className,
                              hasMore && "pe-[var(--control-target-size)]",
                            )}
                            synth={thread.agent_instance}
                            ownerId={
                              thread.agent_instance.requester_id === user?.id
                                ? ""
                                : thread.agent_instance.requester_id
                            }
                            chatTitle={title}
                            channel={channelSource}
                            pin={pin}
                          >
                            {branchStem}
                          </SynthRecentChatLink>
                        ) : (
                          <Link {...linkProps} aria-label={branchLabel}>
                            {branchStem}
                            <ThreadChannelIcon source={channelSource} />
                            {pin}
                            <span className="line-clamp-2 min-w-0 [overflow-wrap:anywhere]">
                              {title}
                            </span>
                            {channelSource && (
                              <span
                                className="bg-muted text-muted-foreground ml-auto inline-flex h-5 max-w-14 shrink-0 items-center rounded-md px-1.5 text-[10px] font-medium"
                                title={`${channelSource.label} channel`}
                              >
                                <span className="truncate">
                                  {channelSource.label}
                                </span>
                              </span>
                            )}
                          </Link>
                        )}
                      </SidebarMenuButton>
                      {hasMore && (
                        <DropdownMenu modal={false}>
                          <DropdownMenuTrigger asChild>
                            <SidebarMenuAction
                              showOnHover
                              className="bg-background/50 hover:bg-background after:left-0!"
                            >
                              <MoreHorizontal />
                              <span className="sr-only">{t.common.more}</span>
                            </SidebarMenuAction>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent
                            className="w-48 rounded-lg"
                            side={"right"}
                            align={"start"}
                          >
                            <DropdownMenuItem
                              onSelect={() => handleTogglePin(thread)}
                            >
                              {pinned ? (
                                <PinOff className="text-muted-foreground" />
                              ) : (
                                <Pin className="text-muted-foreground" />
                              )}
                              <span>
                                {pinned ? t.chats.unpinChat : t.chats.pinChat}
                              </span>
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onSelect={() =>
                                handleRenameClick(
                                  thread.thread_id,
                                  titleOfThread(thread),
                                )
                              }
                            >
                              <Pencil className="text-muted-foreground" />
                              <span>{t.common.rename}</span>
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onSelect={() => handleShare(thread)}
                            >
                              <Share2 className="text-muted-foreground" />
                              <span>{t.common.share}</span>
                            </DropdownMenuItem>
                            <DropdownMenuSub>
                              <DropdownMenuSubTrigger>
                                <Download className="text-muted-foreground" />
                                <span>{t.common.export}</span>
                              </DropdownMenuSubTrigger>
                              <DropdownMenuSubContent>
                                <DropdownMenuItem
                                  onSelect={() =>
                                    handleExport(thread, "markdown")
                                  }
                                >
                                  <FileText className="text-muted-foreground" />
                                  <span>{t.common.exportAsMarkdown}</span>
                                </DropdownMenuItem>
                                <DropdownMenuItem
                                  onSelect={() => handleExport(thread, "json")}
                                >
                                  <FileJson className="text-muted-foreground" />
                                  <span>{t.common.exportAsJSON}</span>
                                </DropdownMenuItem>
                              </DropdownMenuSubContent>
                            </DropdownMenuSub>
                            <ConversationExtensionActions
                              context={{ thread }}
                            />
                            <DropdownMenuSeparator />
                            <DropdownMenuItem
                              onSelect={() =>
                                thread.agent_instance
                                  ? setRemoving({
                                      synth: thread.agent_instance,
                                      threadId: thread.thread_id,
                                      path: pathOfThread(thread),
                                    })
                                  : requestDelete({
                                      thread,
                                      recentThreadId: threads[0]?.thread_id,
                                    })
                              }
                            >
                              <Trash2 className="text-muted-foreground" />
                              <span>
                                {thread.agent_instance
                                  ? t.synths.conversation.removeFromList
                                  : t.common.delete}
                              </span>
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      )}
                    </SidebarMenuItem>
                  );
                }}
              />
              {hasNextPage && threadListModel.canLoadMore && (
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="mx-2 my-1 w-[calc(100%-1rem)] justify-center text-xs"
                    onClick={() => {
                      if (!isFetchingNextPage) void fetchNextPage();
                    }}
                    aria-disabled={isFetchingNextPage}
                    data-testid="recent-chat-list-load-more"
                  >
                    {isFetchingNextPage
                      ? t.chats.loadingMore
                      : t.chats.loadOlderChats}
                  </Button>
                  <div
                    ref={sentinelRef}
                    aria-hidden="true"
                    className="h-px w-full"
                    data-testid="recent-chat-list-sentinel"
                  />
                </>
              )}
            </div>
          </div>
        </SidebarGroupContent>
      </SidebarGroup>

      {/* Outside the changing rows, so a failed removal keeps its question. */}
      {removing && (
        <RemoveConversationDialog
          instance={removing.synth}
          threadId={removing.threadId}
          onClose={() => setRemoving(null)}
          removed={() =>
            // The question's history entry goes first, or it undoes the move.
            closeWorkspaceDialogThen(
              () => setRemoving(null),
              () => {
                if (removing.path === pathname)
                  router.replace("/workspace/chats/new");
              },
            )
          }
        />
      )}

      {/* Rename Dialog */}
      <Dialog open={renameDialogOpen} onOpenChange={setRenameDialogOpen}>
        <DialogContent className="sm:max-w-[425px]">
          <DialogHeader>
            <DialogTitle>{t.common.rename}</DialogTitle>
          </DialogHeader>
          <div className="py-4">
            <Input
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              placeholder={t.common.rename}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !isIMEComposing(e)) {
                  e.preventDefault();
                  handleRenameSubmit();
                }
              }}
            />
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setRenameDialogOpen(false)}
            >
              {t.common.cancel}
            </Button>
            <Button onClick={handleRenameSubmit}>{t.common.save}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
