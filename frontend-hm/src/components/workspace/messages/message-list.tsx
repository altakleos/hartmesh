import type { Message } from "@langchain/langgraph-sdk";
import type { BaseStream } from "@langchain/langgraph-sdk/react";
import {
  ChevronUpIcon,
  GitBranchPlusIcon,
  Loader2Icon,
  MessageCircleIcon,
  MessageSquarePlusIcon,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import {
  Conversation,
  ConversationContent,
  ConversationScrollButton,
  type ConversationProps,
} from "@/components/ai-elements/conversation";
import { Button } from "@/components/ui/button";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { useCopiedTurns } from "@/components/workspace/shared-conversations/history";
import {
  placeNotices,
  type ConversationNotice,
} from "@/core/agent-instances/conversation-notices";
import { isSomeoneElses } from "@/core/agent-instances/conversation-presentation";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { readReconnectRun } from "@/core/api/reconnect-pointer";
import { isArtifactViewPath } from "@/core/artifact-views/contract";
import { indexReportDrafts } from "@/core/artifact-views/report-drafts";
import {
  reportTurns,
  useReportDocuments,
} from "@/core/artifact-views/report-presentation";
import { extractArtifactsFromThread } from "@/core/artifacts/utils";
import type { Translations } from "@/core/i18n";
import { useI18n } from "@/core/i18n/hooks";
import { getArtifactArchiveCandidatesByGroupIndex } from "@/core/messages/artifact-archive";
import {
  extractAssignmentCard,
  getWebPageLinksByGroupIndex,
} from "@/core/messages/chat-tools";
import {
  buildConversationChapters,
  CONVERSATION_OUTLINE_MIN_TURNS,
} from "@/core/messages/conversation-outline";
import {
  deriveAssistantTurnUsageState,
  deriveStableMessageGroups,
  type AssistantTurnUsageState,
} from "@/core/messages/derived-state";
import {
  deriveHumanInputThreadState,
  extractHumanInputRequest,
  shouldClearPendingHumanInputOnThreadError,
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { importedFileReceipt } from "@/core/messages/imported-file";
import {
  modelFailureText,
  readModelFailure,
  resendTarget,
  type ModelFailure,
} from "@/core/messages/model-failure";
import { caption, readLine } from "@/core/messages/model-line";
import {
  getMessageRunId,
  getRunTurnResultsByGroupIndex,
} from "@/core/messages/run-duration";
import type { SentTurn } from "@/core/messages/sent-turn";
import { readServiceQuestionCard } from "@/core/messages/service-question";
import { getToolCalls, readToolCallList } from "@/core/messages/tool-calls";
import { runningToolStepHeading } from "@/core/messages/tool-step";
import {
  buildTokenDebugSteps,
  type TokenDebugStep,
  type TokenUsageInlineMode,
} from "@/core/messages/usage-model";
import {
  areStreamMetadataSnapshotsEqual,
  extractContentFromMessage,
  extractPresentFilesFromMessage,
  extractTextFromMessage,
  getAssistantTurnCopyData,
  getBranchableAssistantGroupIds,
  getLatestEditableTurn,
  getStreamMetadataSnapshot,
  getStreamingMessageLookup,
  hasContent,
  hasPresentFiles,
  hasReasoning,
  hasToolCalls,
  interruptionNotice,
  isAssistantMessageGroupStreaming,
  isGuardedStreamInterruption,
  isHiddenFromUIMessage,
  type MessageGroup as ThreadMessageGroup,
  type StreamMetadataSnapshot,
} from "@/core/messages/utils";
import { getWorkspaceChangeAnchorGroupIndices } from "@/core/messages/workspace-change-anchor";
import { scheduledOrigin } from "@/core/scheduled-tasks/origin";
import {
  buildMessageSidecarContext,
  type SidecarContext,
} from "@/core/sidecar";
import type { Subtask } from "@/core/tasks";
import { useUpdateSubtask } from "@/core/tasks/context";
import {
  sharedSubtaskDispatches,
  subtaskDispatchKey,
  subtaskDispatchRuns,
} from "@/core/tasks/lifecycle";
import {
  interruptedResultText,
  resolveSubtaskDescription,
} from "@/core/tasks/presentation";
import {
  derivePendingSubtaskStatus,
  findSubtaskToolResult,
  parseSubtaskResult,
} from "@/core/tasks/subtask-result";
import type { AgentTarget } from "@/core/telegram-bots/web-pages";
import type { AgentThreadState } from "@/core/threads";
import type { ReplyIssue } from "@/core/threads/types";
import { stringArg } from "@/core/tools/utils";
import {
  runActivityLabel,
  useTurnProgress,
  useWorkspaceStartingLong,
} from "@/core/turn-progress";
import { formatUploadSize } from "@/core/uploads/file-validation";
import { useCanHover } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { ArtifactFileList } from "../artifacts/artifact-file-list";
import { ReportReplyFiles } from "../artifacts/report-cards";
import { useMaybeBrowserView } from "../browser-view";
import { ServiceNoticeMessages } from "../connections/service-notices";
import { CopyButton } from "../copy-button";
import { useMaybeSidecar } from "../sidecar/context";
import { Tooltip } from "../tooltip";

import { AssignmentCard } from "./assignment-card";
import { ThreadContext } from "./context";
import { ConversationNotices } from "./conversation-notices";
import { ConversationOutline } from "./conversation-outline";
import {
  HumanInputCard,
  type HumanInputSubmitResult,
} from "./human-input-card";
import { MarkdownContent } from "./markdown-content";
import { MessageGroup } from "./message-group";
import { MessageListItem } from "./message-list-item";
import {
  MessageTokenUsageDebugList,
  MessageTokenUsageList,
} from "./message-token-usage";
import { ReplyActions } from "./reply-actions";
import { ReplyStatus } from "./reply-status";
import { RunActivity, RunDuration } from "./run-duration";
import {
  SentMessageScroll,
  sentGroupIndex,
  type SentScrollControl,
} from "./sent-message-scroll";
import { ServiceQuestionCard } from "./service-question-card";
import { MessageListSkeleton } from "./skeleton";
import { SubtaskCard } from "./subtask-card";
import {
  VirtualMessageList,
  type VirtualMessageListHandle,
} from "./virtual-message-list";
import { WebPageLinks } from "./web-page-links";

const EMPTY_TOKEN_DEBUG_STEPS: TokenDebugStep[] = [];
const EMPTY_ARTIFACT_PATHS: readonly string[] = [];

type SettledStreamMetadataState = {
  threadId: string;
  snapshot: StreamMetadataSnapshot;
};

function latestReplyCopyText(messages: Message[], t: Translations) {
  const text = messages.map((message) => {
    if (isGuardedStreamInterruption(message)) {
      return interruptedResultText(extractTextFromMessage(message));
    }
    return (
      modelFailureText(message, t.chatModels) ?? extractTextFromMessage(message)
    );
  });
  // An unfinished fence can start in any earlier part of the same reply.
  if (messages.some(isGuardedStreamInterruption))
    text.unshift(interruptionNotice(t.interruptedReply));
  return text.filter(Boolean).join("\n\n");
}

function sameStrings(previous: readonly string[], next: readonly string[]) {
  return (
    previous.length === next.length &&
    previous.every((value, index) => value === next[index])
  );
}

function useStableArtifactPaths(paths: readonly string[] | undefined) {
  const previousPathsRef = useRef<readonly string[]>(EMPTY_ARTIFACT_PATHS);
  return useMemo(() => {
    const nextPaths = paths ?? EMPTY_ARTIFACT_PATHS;
    const previousPaths = previousPathsRef.current;
    if (sameStrings(previousPaths, nextPaths)) {
      return previousPaths;
    }
    previousPathsRef.current = nextPaths;
    return nextPaths;
  }, [paths]);
}

function useStableMessageGroups(
  messages: Message[],
  isLoading: boolean,
): ThreadMessageGroup[] {
  const previousGroupsRef = useRef<ThreadMessageGroup[]>([]);
  const previousIsLoadingRef = useRef(false);
  return useMemo(() => {
    const previousGroups = previousGroupsRef.current;
    const stableGroups = deriveStableMessageGroups(
      messages,
      isLoading,
      previousGroups,
      previousIsLoadingRef.current,
    );
    previousGroupsRef.current = stableGroups;
    previousIsLoadingRef.current = isLoading;
    return stableGroups;
  }, [isLoading, messages]);
}

export const MESSAGE_LIST_DEFAULT_PADDING_BOTTOM = 24;

const LOAD_MORE_HISTORY_THROTTLE_MS = 1200;

const SELECTION_TOOLBAR_MARGIN = 8;
// Approximate rendered height of the pill (p-1 padding + h-8 button). Used only
// to decide whether the toolbar fits above the selection; exact height isn't
// needed because we flip below when space is tight.
const SELECTION_TOOLBAR_ESTIMATED_HEIGHT = 48;

type SelectionToolbarState = {
  context: SidecarContext;
  x: number;
  y: number;
  placement: "top" | "bottom";
};

export function LoadMoreHistoryIndicator({
  isLoading,
  hasMore,
  loadMore,
}: {
  isLoading?: boolean;
  hasMore?: boolean;
  loadMore?: () => void | Promise<boolean>;
}) {
  const { t } = useI18n();
  const [loadFailed, setLoadFailed] = useState(false);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastLoadRef = useRef(0);

  const loadPage = useCallback(() => {
    void Promise.resolve(loadMore?.()).then(
      (loaded) => setLoadFailed(loaded === false),
      () => setLoadFailed(true),
    );
  }, [loadMore]);

  const throttledLoadMore = useCallback(() => {
    if (!hasMore || isLoading || loadFailed) {
      return;
    }

    const now = Date.now();
    const remaining =
      LOAD_MORE_HISTORY_THROTTLE_MS - (now - lastLoadRef.current);

    if (remaining <= 0) {
      lastLoadRef.current = now;
      loadPage();
      return;
    }

    if (timeoutRef.current) {
      return;
    }

    timeoutRef.current = setTimeout(() => {
      timeoutRef.current = null;
      if (!hasMore || isLoading) {
        return;
      }
      lastLoadRef.current = Date.now();
      loadPage();
    }, remaining);
  }, [hasMore, isLoading, loadFailed, loadPage]);

  useEffect(() => {
    const element = sentinelRef.current;
    if (!element || !hasMore) {
      return;
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) {
          throttledLoadMore();
        }
      },
      {
        rootMargin: "120px 0px 0px 0px",
      },
    );

    observer.observe(element);

    return () => {
      observer.disconnect();
    };
  }, [hasMore, throttledLoadMore]);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    };
  }, [throttledLoadMore]);

  if (loadFailed) {
    return (
      <div className="flex flex-wrap items-center justify-center gap-2">
        <p className="text-destructive text-sm" role="alert">
          {t.chat.earlierMessagesFailed}
        </p>
        <Button
          variant="outline"
          size="sm"
          disabled={isLoading}
          onClick={loadPage}
        >
          {t.chat.retryEarlierMessages}
        </Button>
      </div>
    );
  }

  if (!hasMore && !isLoading) {
    return null;
  }

  return (
    <div ref={sentinelRef} className="flex w-full justify-center">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="text-muted-foreground hover:text-foreground rounded-full px-3"
        disabled={(isLoading ?? false) || !hasMore}
        onClick={throttledLoadMore}
      >
        {isLoading ? (
          <>
            <Loader2Icon className="mr-2 size-4 animate-spin" />
            {t.common.loading}
          </>
        ) : (
          <>
            <ChevronUpIcon className="mr-2 size-4" />
            {t.common.loadMore}
          </>
        )}
      </Button>
    </div>
  );
}

const NO_NOTICES: readonly ConversationNotice[] = [];
const NO_TIMES: ReadonlyMap<string, number> = new Map();

export function MessageList({
  sentTurn,
  firstSynthOffer,
  showPackageOrigins = false,
  agentTarget,
  synth,
  givesAssignments = false,
  archiveDownloadsEnabled = true,
  className,
  testId,
  threadId,
  thread,
  paddingBottom = MESSAGE_LIST_DEFAULT_PADDING_BOTTOM,
  tokenUsageInlineMode = "off",
  hasMoreHistory,
  loadMoreHistory,
  isHistoryLoading,
  onRegenerateMessage,
  onResendMessage,
  onEditAndRegenerateMessage,
  onSubmitHumanInput,
  onBranchTurn,
  canRegenerate = false,
  activeRunId,
  activeRunStartedAt = null,
  canEdit = false,
  canBranch = false,
  synthReader,
  notices = NO_NOTICES,
  messageTimes = NO_TIMES,
  enableSidecarActions = true,
  enableConversationOutline = false,
  replyIssues,
  stoppedBeforeReply,
  sidecarSurface = false,
  initialScroll = "smooth",
  resizeScroll = "smooth",
}: {
  sentTurn?: SentTurn | null;
  firstSynthOffer?: ReactNode;
  showPackageOrigins?: boolean;
  /** Whose conversation this is; without one no link under an answer is drawn. */
  agentTarget?: AgentTarget;
  /** The synth whose conversation this is, while its details are known. */
  synth?: SynthDetail | null;
  /** Whether a proposed assignment is given here rather than in Telegram. */
  givesAssignments?: boolean;
  archiveDownloadsEnabled?: boolean;
  className?: string;
  testId?: string;
  threadId: string;
  thread: BaseStream<AgentThreadState>;
  paddingBottom?: number;
  tokenUsageInlineMode?: TokenUsageInlineMode;
  hasMoreHistory?: boolean;
  loadMoreHistory?: () => void | Promise<boolean>;
  isHistoryLoading?: boolean;
  onResendMessage?: (threadId: string, notice: string) => Promise<void>;
  onRegenerateMessage?: (
    messageId: string,
    supersededMessageIds: string[],
    onAdmissionRefused?: () => void,
  ) => boolean | void | Promise<boolean | void>;
  onEditAndRegenerateMessage?: (
    messageId: string,
    replacementText: string,
  ) => boolean | Promise<boolean>;
  onSubmitHumanInput?: (
    request: HumanInputRequest,
    response: HumanInputResponse,
  ) => HumanInputSubmitResult | Promise<HumanInputSubmitResult>;
  onBranchTurn?: (
    messageId: string,
    messageIds: string[],
  ) => void | Promise<void>;
  canRegenerate?: boolean;
  /**
   * The run still taking Queue/Steer inputs. Its groups stay live even when a
   * steered message has started a later group.
   */
  activeRunId?: string;
  /** Server start (epoch ms) of the active run, when known. */
  activeRunStartedAt?: number | null;
  canEdit?: boolean;
  canBranch?: boolean;
  /** Who reads a conversation with a synth: only their own messages are theirs to change. */
  synthReader?: string;
  notices?: readonly ConversationNotice[];
  messageTimes?: ReadonlyMap<string, number>;
  enableSidecarActions?: boolean;
  enableConversationOutline?: boolean;
  replyIssues?: readonly ReplyIssue[];
  stoppedBeforeReply?: { messageId: string; again?: () => void };
  sidecarSurface?: boolean;
  initialScroll?: ConversationProps["initial"];
  resizeScroll?: ConversationProps["resize"];
}) {
  const { t } = useI18n();
  const canHover = useCanHover();
  const sidecar = useMaybeSidecar();
  const [selectionToolbar, setSelectionToolbar] =
    useState<SelectionToolbarState | null>(null);
  const copiedTurns = useCopiedTurns();
  const messages = thread.messages;
  const showReplyDetails = replyIssues !== undefined;
  const [editRequest, setEditRequest] = useState<{
    id: string;
    number: number;
  } | null>(null);
  // A task card owns its failure. Use the saved notice even if this run
  // has aged out of the short task history, without a second chat warning.
  const { display, taskFailures } = useMemo(() => {
    const taskFailures = new Map<string, ModelFailure>();
    if (
      showPackageOrigins ||
      synthReader !== undefined ||
      !messages.some(scheduledOrigin)
    )
      return { display: messages, taskFailures };
    let task: string | undefined;
    const display = messages.filter((message) => {
      if (message.type === "human")
        task = scheduledOrigin(message)?.task_run_id;
      if (task && message.type === "ai") {
        const failure = readModelFailure(message.additional_kwargs);
        if (failure) {
          taskFailures.set(task, failure);
          return false;
        }
      }
      return true;
    });
    return { display, taskFailures };
  }, [messages, showPackageOrigins, synthReader]);
  const groupedMessages = useStableMessageGroups(display, thread.isLoading);
  // What the activity row says while the turn runs: the stage this thread's
  // run reported (preparing, starting a workspace, thinking) until the model
  // has shown a tool card or answer text, then "Working…" beside the clock.
  // The stages arrive before any model token, so the first honest word
  // appears within the run's first moments rather than at its first tool call.
  const turnProgress = useTurnProgress(threadId);
  const conversation = useConversationFiles();
  const workspaceStartingLong = useWorkspaceStartingLong(
    conversation.agent ? turnProgress : null,
  );
  const activityLabel = useMemo(
    () =>
      runActivityLabel({
        isLoading: thread.isLoading,
        messages,
        progress: turnProgress,
        t,
        agentName: conversation.agent?.name,
        workspaceStartingLong,
      }),
    [
      thread.isLoading,
      messages,
      turnProgress,
      t,
      conversation.agent?.name,
      workspaceStartingLong,
    ],
  );
  const [releasedTurn, setReleasedTurn] = useState<string>();
  const sentIndex = useMemo(
    () =>
      sentTurn?.optimisticId === releasedTurn
        ? -1
        : sentGroupIndex(groupedMessages, sentTurn),
    [groupedMessages, sentTurn, releasedTurn],
  );
  const sentScroll = useRef<SentScrollControl>({ holding: false });
  const footer = useRef<HTMLDivElement>(null);
  const chapters = useMemo(
    () =>
      buildConversationChapters(
        groupedMessages,
        t.conversation.outlineAttachmentFallback,
      ),
    [groupedMessages, t.conversation.outlineAttachmentFallback],
  );
  const conversationOutlineEnabled =
    enableConversationOutline &&
    chapters.length >= CONVERSATION_OUTLINE_MIN_TURNS;
  const virtualMessageListRef = useRef<VirtualMessageListHandle | null>(null);
  const [activeChapter, setActiveChapter] = useState<{
    threadId: string;
    chapterId: string;
  } | null>(null);
  const activeChapterId =
    activeChapter?.threadId === threadId &&
    chapters.some((chapter) => chapter.id === activeChapter.chapterId)
      ? activeChapter.chapterId
      : (chapters.at(-1)?.id ?? null);
  const handleActiveGroupChange = useCallback(
    (groupIndex: number) => {
      let chapterId: string | undefined;
      for (const chapter of chapters) {
        if (chapter.groupIndex > groupIndex) {
          break;
        }
        chapterId = chapter.id;
      }
      if (chapterId) {
        setActiveChapter((current) =>
          current?.threadId === threadId && current.chapterId === chapterId
            ? current
            : { threadId, chapterId },
        );
      }
    },
    [chapters, threadId],
  );
  const handleChapterSelect = useCallback(
    (chapterId: string) => {
      const chapter = chapters.find((candidate) => candidate.id === chapterId);
      if (!chapter) {
        return;
      }
      setActiveChapter({ threadId, chapterId });
      sentScroll.current.clear?.();
      virtualMessageListRef.current?.scrollToGroup(chapter.groupIndex, {
        align: "start",
        behavior: "auto",
      });
    },
    [chapters, threadId],
  );
  const browserView = useMaybeBrowserView();
  const pushBrowserFrame = browserView?.pushFrame;
  const messageCount = messages.length;
  // Use the local loading edge until the active run's server start is known.
  const [turnStartTime, setTurnStartTime] = useState<number | null>(() =>
    thread.isLoading ? Date.now() : null,
  );
  const turnStartTimeRef = useRef(turnStartTime);
  const [clientDurationsByGroupId, setClientDurationsByGroupId] = useState<
    ReadonlyMap<string, number>
  >(() => new Map());
  const prevIsLoading = useRef(thread.isLoading);

  useEffect(() => {
    if (thread.isLoading && !prevIsLoading.current) {
      const now = Date.now();
      turnStartTimeRef.current = now;
      setTurnStartTime(now);
    } else if (!thread.isLoading && prevIsLoading.current) {
      const startTime = turnStartTimeRef.current;
      const lastAssistantGroup = [...groupedMessages]
        .reverse()
        .find((group) => group.type !== "human" && group.id);
      if (startTime !== null && lastAssistantGroup?.id && !thread.error) {
        const duration = Math.max(
          0,
          Math.floor((Date.now() - startTime) / 1000),
        );
        const key = `${threadId}:${lastAssistantGroup.id}`;
        setClientDurationsByGroupId((current) => {
          const next = new Map(current);
          next.set(key, duration);
          return next;
        });
      }
      turnStartTimeRef.current = null;
      setTurnStartTime(null);
    }
    prevIsLoading.current = thread.isLoading;
  }, [groupedMessages, thread.error, thread.isLoading, threadId]);

  useEffect(() => {
    const startTime = turnStartTimeRef.current;
    if (
      !thread.isLoading ||
      startTime === null ||
      activeRunStartedAt === null ||
      activeRunStartedAt >= startTime
    )
      return;
    turnStartTimeRef.current = activeRunStartedAt;
    setTurnStartTime(activeRunStartedAt);
  }, [activeRunStartedAt, thread.isLoading]);

  useEffect(() => {
    // Only the primary chat surface drives the shared browser panel. The
    // sidecar renders a different thread's messages against the same
    // BrowserViewProvider; pushing its frames would make the panel resolve
    // another thread's screenshot with the primary threadId (404 / wrong page).
    if (sidecarSurface || !pushBrowserFrame) {
      return;
    }
    for (let i = messages.length - 1; i >= 0; i--) {
      const message = messages[i];
      if (message?.type !== "tool") {
        continue;
      }
      const meta = (
        message.additional_kwargs as
          | {
              browser_view?: {
                screenshot?: string;
                url?: string;
                title?: string;
              };
            }
          | undefined
      )?.browser_view;
      if (meta && typeof meta.screenshot === "string") {
        pushBrowserFrame({
          screenshot: meta.screenshot,
          url: meta.url,
          title: meta.title,
        });
        return;
      }
    }
    // messages is intentionally read (not a dep) so token updates do not
    // repeatedly scan long history looking for the last browser frame.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messageCount, pushBrowserFrame, sidecarSurface]);
  const [regeneratingMessageId, setRegeneratingMessageId] = useState<
    string | null
  >(null);
  const replyMoreRef = useRef<HTMLButtonElement>(null);
  const [refocusReplyMore, setRefocusReplyMore] = useState<{
    threadId: string;
    messageId: string;
  } | null>(null);
  const [pendingHumanInputRequestIds, setPendingHumanInputRequestIds] =
    useState<Set<string>>(() => new Set());
  const previousHumanInputThreadError = useRef<unknown>(thread.error);
  const [branchingMessageId, setBranchingMessageId] = useState<string | null>(
    null,
  );
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const hasActiveAssistantText = useMemo(() => {
    let lastHumanIndex = -1;
    for (let i = groupedMessages.length - 1; i >= 0; i--) {
      if (groupedMessages[i]?.type === "human") {
        lastHumanIndex = i;
        break;
      }
    }
    if (lastHumanIndex === -1) return false;
    return groupedMessages
      .slice(lastHumanIndex)
      .some((g) => g.type === "assistant");
  }, [groupedMessages]);
  const updateSubtask = useUpdateSubtask();
  const liveRunId = thread.isLoading
    ? (readReconnectRun(threadId) ?? activeRunId)
    : undefined;
  const dispatchRunsRef = useRef<ReadonlyMap<string, string>>(new Map());
  const { dispatchRuns, sharedDispatches } = useMemo(() => {
    const dispatchRuns = subtaskDispatchRuns(
      messages,
      liveRunId,
      dispatchRunsRef.current,
    );
    dispatchRunsRef.current = dispatchRuns;
    return {
      dispatchRuns,
      sharedDispatches: sharedSubtaskDispatches(messages, dispatchRuns),
    };
  }, [messages, liveRunId]);
  const lastGroupIndex = groupedMessages.length - 1;
  const isGroupLoading = useCallback(
    (groupIndex: number) =>
      thread.isLoading &&
      (groupIndex === lastGroupIndex ||
        (!!activeRunId &&
          Boolean(
            groupedMessages[groupIndex]?.messages.some(
              (message) =>
                (getMessageRunId(message) ??
                  message.additional_kwargs?.run_id) === activeRunId,
            ),
          ))),
    [activeRunId, groupedMessages, lastGroupIndex, thread.isLoading],
  );
  // A run that took a Steer input cannot be replayed from only part of it.
  const isSteeredRun = useCallback(
    (message: Message) => {
      const runId =
        getMessageRunId(message) ?? message.additional_kwargs?.run_id;
      const applied = thread.values.applied_run_inputs;
      return !!applied?.ids.length && runId === applied.run_id;
    },
    [thread.values.applied_run_inputs],
  );
  const previousTurnUsageStateRef = useRef<AssistantTurnUsageState | undefined>(
    undefined,
  );
  const turnUsageMessagesByGroupIndex = useMemo(() => {
    const state = deriveAssistantTurnUsageState(
      groupedMessages,
      previousTurnUsageStateRef.current,
    );
    previousTurnUsageStateRef.current = state;
    return state.byGroupIndex;
  }, [groupedMessages]);
  const runTurnResultsByGroupIndex = useMemo(
    () => getRunTurnResultsByGroupIndex(groupedMessages),
    [groupedMessages],
  );
  const offerGroup =
    firstSynthOffer && hasMoreHistory === false && !isHistoryLoading
      ? runTurnResultsByGroupIndex.findIndex(
          (results, index) =>
            results.some((result) => result.outcome === "finished") ||
            groupedMessages[index]?.messages.some(
              (message) =>
                message.type === "ai" &&
                !getMessageRunId(message) &&
                message.additional_kwargs?.turn_outcome === "finished",
            ),
        )
      : -1;
  const artifactArchiveCandidatesByGroupIndex = useMemo(
    () => getArtifactArchiveCandidatesByGroupIndex(groupedMessages),
    [groupedMessages],
  );
  const webPageLinksByGroupIndex = useMemo(
    () => getWebPageLinksByGroupIndex(groupedMessages),
    [groupedMessages],
  );
  const workspaceChangeAnchorGroupIndices = useMemo(
    () => getWorkspaceChangeAnchorGroupIndices(groupedMessages),
    [groupedMessages],
  );
  useEffect(() => {
    setClientDurationsByGroupId((current) => {
      let next: Map<string, number> | undefined;
      runTurnResultsByGroupIndex.forEach((displays, groupIndex) => {
        const groupId = groupedMessages[groupIndex]?.id;
        if (displays.length === 0 || !groupId) {
          return;
        }
        const key = `${threadId}:${groupId}`;
        if (!current.has(key)) {
          return;
        }
        next ??= new Map(current);
        next.delete(key);
      });
      return next ?? current;
    });
  }, [groupedMessages, runTurnResultsByGroupIndex, threadId]);
  const tokenDebugSteps = useMemo(
    () =>
      tokenUsageInlineMode === "step_debug"
        ? buildTokenDebugSteps(messages, t)
        : EMPTY_TOKEN_DEBUG_STEPS,
    [messages, t, tokenUsageInlineMode],
  );
  const showTokenDebugSummaries = tokenUsageInlineMode === "step_debug";
  const tokenDebugStepsByMessageId = useMemo(() => {
    const stepsByMessageId = new Map<string, TokenDebugStep[]>();
    for (const step of tokenDebugSteps) {
      const messageId = step.messageId;
      if (!messageId) {
        continue;
      }
      const steps = stepsByMessageId.get(messageId);
      if (steps) {
        steps.push(step);
      } else {
        stepsByMessageId.set(messageId, [step]);
      }
    }
    return stepsByMessageId;
  }, [tokenDebugSteps]);
  const getTokenDebugStepsForMessages = useCallback(
    (groupMessages: Message[]) => {
      if (!showTokenDebugSummaries) {
        return EMPTY_TOKEN_DEBUG_STEPS;
      }
      const steps: TokenDebugStep[] = [];
      for (const message of groupMessages) {
        if (!message.id) {
          continue;
        }
        const matched = tokenDebugStepsByMessageId.get(message.id);
        if (matched) {
          steps.push(...matched);
        }
      }
      return steps;
    },
    [showTokenDebugSummaries, tokenDebugStepsByMessageId],
  );
  const [settledStreamMetadataState, setSettledStreamMetadataState] =
    useState<SettledStreamMetadataState>();
  useEffect(() => {
    if (thread.isLoading) {
      return;
    }
    const snapshot = getStreamMetadataSnapshot(
      messages,
      thread.getMessagesMetadata,
    );
    setSettledStreamMetadataState((previous) => {
      if (
        previous?.threadId === threadId &&
        areStreamMetadataSnapshotsEqual(previous.snapshot, snapshot)
      ) {
        return previous;
      }
      return { threadId, snapshot };
    });
  }, [messages, thread.getMessagesMetadata, thread.isLoading, threadId]);
  const settledStreamMetadata =
    settledStreamMetadataState?.threadId === threadId
      ? settledStreamMetadataState.snapshot
      : undefined;
  const streamingMessages = useMemo(
    () =>
      getStreamingMessageLookup(
        messages,
        thread.isLoading,
        thread.getMessagesMetadata,
        settledStreamMetadata,
      ),
    [
      messages,
      settledStreamMetadata,
      thread.getMessagesMetadata,
      thread.isLoading,
    ],
  );

  const humanInputState = useMemo(
    () =>
      deriveHumanInputThreadState(
        messages,
        (message) => !isHiddenFromUIMessage(message),
      ),
    [messages],
  );

  useEffect(() => {
    if (pendingHumanInputRequestIds.size === 0) {
      return;
    }
    setPendingHumanInputRequestIds((previous) => {
      const next = new Set(previous);
      for (const requestId of previous) {
        if (humanInputState.answeredResponses.has(requestId)) {
          next.delete(requestId);
        }
      }
      return next.size === previous.size ? previous : next;
    });
  }, [humanInputState.answeredResponses, pendingHumanInputRequestIds.size]);

  useEffect(() => {
    const previousError = previousHumanInputThreadError.current;
    previousHumanInputThreadError.current = thread.error;

    if (
      !shouldClearPendingHumanInputOnThreadError({
        currentError: thread.error,
        pendingRequestCount: pendingHumanInputRequestIds.size,
        previousError,
      })
    ) {
      return;
    }

    // `sendMessage` can return after dispatching while the SDK stream later
    // reports an async error through `thread.error`. In that case the hidden
    // human reply never reaches history, so unlock the card for retry.
    setPendingHumanInputRequestIds(new Set());
  }, [pendingHumanInputRequestIds.size, thread.error]);

  const clearPendingHumanInput = useCallback((requestId: string) => {
    setPendingHumanInputRequestIds((previous) => {
      if (!previous.has(requestId)) {
        return previous;
      }
      const next = new Set(previous);
      next.delete(requestId);
      return next;
    });
  }, []);

  const handleSubmitHumanInput = useCallback(
    async (request: HumanInputRequest, response: HumanInputResponse) => {
      setPendingHumanInputRequestIds((previous) => {
        const next = new Set(previous);
        next.add(request.request_id);
        return next;
      });

      try {
        const result = await onSubmitHumanInput?.(request, response);
        if (result === false) {
          clearPendingHumanInput(request.request_id);
        }
        return result;
      } catch (error) {
        clearPendingHumanInput(request.request_id);
        if (!showReplyDetails)
          toast.error(error instanceof Error ? error.message : String(error));
        return false;
      }
    },
    [clearPendingHumanInput, onSubmitHumanInput, showReplyDetails],
  );

  const { latestHumanGroupIndex, latestAnswerGroupIndex } = useMemo(() => {
    let latestAnswerGroupIndex = -1;
    for (let index = groupedMessages.length - 1; index >= 0; index -= 1) {
      const type = groupedMessages[index]?.type;
      if (type === "human") {
        return { latestHumanGroupIndex: index, latestAnswerGroupIndex };
      }
      if (
        latestAnswerGroupIndex === -1 &&
        (type === "assistant" || type === "assistant:present-files")
      ) {
        latestAnswerGroupIndex = index;
      }
    }
    return { latestHumanGroupIndex: -1, latestAnswerGroupIndex };
  }, [groupedMessages]);
  const latestActionIndex = thread.isLoading ? -1 : latestAnswerGroupIndex;
  const { latestHuman, latestAssistantMessages } = useMemo(() => {
    // Presentation can omit an empty final message, or group it separately
    // from its files. Replay and branching still use the complete turn.
    let humanIndex = messages.length - 1;
    for (; humanIndex >= 0; humanIndex -= 1) {
      const message = messages[humanIndex];
      if (message?.type === "human" && !isHiddenFromUIMessage(message)) break;
    }
    return {
      latestHuman: messages[humanIndex],
      latestAssistantMessages: messages
        .slice(humanIndex + 1)
        .filter(
          (message) => message.type === "ai" && !isHiddenFromUIMessage(message),
        ),
    };
  }, [messages]);
  const latestAssistantTarget = latestAssistantMessages.at(-1);
  const deferredFileGroups = useMemo(() => {
    const placements = new Map<number, number[]>();
    const moved = new Set<number>();
    if (!showReplyDetails) return { placements, moved };
    let lastAnswer = -1;
    let fileGroups: number[] = [];
    const collect = () => {
      for (const index of fileGroups) {
        if (index >= lastAnswer) continue;
        const entries = placements.get(lastAnswer) ?? [];
        entries.push(index);
        placements.set(lastAnswer, entries);
        moved.add(index);
      }
      lastAnswer = -1;
      fileGroups = [];
    };
    groupedMessages.forEach((group, index) => {
      if (group.type === "human") collect();
      if (group.type === "assistant") lastAnswer = index;
      if (group.type === "assistant:present-files") fileGroups.push(index);
    });
    collect();
    return { placements, moved };
  }, [groupedMessages, showReplyDetails]);
  const reportPresentation = useMemo(
    () => reportTurns(groupedMessages),
    [groupedMessages],
  );
  const reportFileGroups = reportPresentation.byGroup;
  const mock = useContext(ThreadContext)?.isMock;
  const reports = useReportDocuments(
    threadId,
    reportPresentation.turns.flatMap(({ files }) => files),
    mock,
  );
  const reportDrafts = indexReportDrafts(reports.documents);
  const replyIssueByIndex = useMemo(() => {
    const lastGroupByRun = new Map<string, number>();
    const lastGroupByPrompt = new Map<string, number>();
    let promptId: string | undefined;
    groupedMessages.forEach((group, index) => {
      for (const message of group.messages) {
        const run = getMessageRunId(message);
        if (run) lastGroupByRun.set(run, index);
        if (message.type === "human") promptId = message.id;
      }
      if (promptId) lastGroupByPrompt.set(promptId, index);
    });
    const anchored = new Map<number, ReplyIssue["kind"]>();
    for (const issue of replyIssues ?? []) {
      const index =
        lastGroupByRun.get(issue.runId) ??
        (issue.anchorId ? lastGroupByPrompt.get(issue.anchorId) : undefined);
      if (index !== undefined) anchored.set(index, issue.kind);
    }
    return anchored;
  }, [groupedMessages, replyIssues]);
  const branchableAssistantGroupIds = useMemo(
    () => getBranchableAssistantGroupIds(groupedMessages, thread.isLoading),
    [groupedMessages, thread.isLoading],
  );
  const latestEditableTurn = useMemo(
    () => getLatestEditableTurn(groupedMessages, thread.isLoading),
    [groupedMessages, thread.isLoading],
  );
  const latestEditableHumanMessageId =
    latestEditableTurn &&
    !scheduledOrigin(latestEditableTurn.humanMessage) &&
    latestAssistantTarget &&
    extractTextFromMessage(latestAssistantTarget).trim() &&
    !hasToolCalls(latestAssistantTarget) &&
    readToolCallList(latestAssistantTarget.additional_kwargs?.tool_calls)
      ?.length === 0
      ? latestEditableTurn?.humanMessage.id
      : undefined;
  // The reply to someone else's message is not the reader's to repeat.
  const someoneElsesGroups = useMemo(() => {
    const indices = new Set<number>();
    if (synthReader === undefined) return indices;
    let elses = false;
    groupedMessages.forEach((group, index) => {
      const human = group.messages.find((message) => message.type === "human");
      if (group.type === "human" && human)
        elses = isSomeoneElses(human, synthReader);
      if (elses) indices.add(index);
    });
    return indices;
  }, [groupedMessages, synthReader]);
  const placed = useMemo(
    () =>
      placeNotices(
        groupedMessages,
        messageTimes,
        notices,
        hasMoreHistory === true,
      ),
    [groupedMessages, messageTimes, notices, hasMoreHistory],
  );
  const [resending, setResending] = useState<string>();
  const [focusedNotice, setFocusedNotice] = useState<{
    thread: string;
    id: string;
  }>();
  const noticeAnchor = useRef<HTMLDivElement>(null);
  // Crossing the live/settled boundary can replace a row. Keep focus
  // through that transition, unless the reader has moved on.
  useLayoutEffect(() => {
    if (focusedNotice?.thread !== threadId) return;
    const current = document.activeElement;
    if (
      current === document.body ||
      current === noticeAnchor.current?.closest('[role="region"]')
    ) {
      noticeAnchor.current?.focus({ preventScroll: true });
    }
  });
  useEffect(() => {
    if (!focusedNotice) return;
    const release = () => setFocusedNotice(undefined);
    const leave = (event: FocusEvent) => {
      if (event.target !== noticeAnchor.current) release();
    };
    document.addEventListener("pointerdown", release, true);
    document.addEventListener("focusin", leave, true);
    return () => {
      document.removeEventListener("pointerdown", release, true);
      document.removeEventListener("focusin", leave, true);
    };
  }, [focusedNotice]);
  const retryable = onResendMessage && resendTarget(messages);
  const replayActionBusy =
    resending != null ||
    regeneratingMessageId != null ||
    branchingMessageId != null ||
    editingMessageId != null;

  const clearSelectionToolbar = useCallback(() => {
    setSelectionToolbar(null);
  }, []);

  useEffect(() => {
    if (!selectionToolbar) {
      return;
    }

    const hideOnScroll = () => {
      setSelectionToolbar(null);
    };
    const hideOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelectionToolbar(null);
      }
    };

    window.addEventListener("scroll", hideOnScroll, true);
    document.addEventListener("keydown", hideOnEscape);
    return () => {
      window.removeEventListener("scroll", hideOnScroll, true);
      document.removeEventListener("keydown", hideOnEscape);
    };
  }, [selectionToolbar]);

  const handleAssistantTextSelection = useCallback(
    (
      event: MouseEvent<HTMLDivElement>,
      message: Message,
      displayIndex: number,
    ) => {
      if (
        !enableSidecarActions ||
        thread.isLoading ||
        !sidecar ||
        message.type !== "ai"
      ) {
        return;
      }

      const selection = window.getSelection();
      const selectedText = selection?.toString().trim();
      if (
        !selection ||
        selection.isCollapsed ||
        !selectedText ||
        selection.rangeCount === 0
      ) {
        setSelectionToolbar(null);
        return;
      }

      if (!selection.anchorNode || !selection.focusNode) {
        return;
      }

      // Widen containment to the shared assistant-turn container so a selection
      // that spans multiple AI messages within the same turn still yields a
      // toolbar (#3553). Fall back to the per-message wrapper if the turn
      // container can't be found.
      const turnContainer =
        event.currentTarget.closest<HTMLElement>("[data-assistant-turn]") ??
        event.currentTarget;
      if (!turnContainer.contains(selection.anchorNode)) {
        return;
      }
      if (!turnContainer.contains(selection.focusNode)) {
        // The selection leaked into another turn/message; the quote would be
        // ambiguous, so surface a hint instead of failing silently.
        toast.info(t.sidecar.selectionCrossesMessages);
        setSelectionToolbar(null);
        return;
      }

      const nextContext = buildMessageSidecarContext(message, displayIndex, {
        selectedText,
      });
      if (!nextContext) {
        return;
      }

      // The pill is rendered with `-translate-y-full`, so anchoring it at
      // `rect.top` moves it up by its own height. When the selection sits near
      // the viewport top there isn't room above, so flip it below the selection
      // to keep both actions reachable (#3551).
      const rect = selection.getRangeAt(0).getBoundingClientRect();
      const fitsAbove =
        rect.top -
          SELECTION_TOOLBAR_MARGIN -
          SELECTION_TOOLBAR_ESTIMATED_HEIGHT >=
        0;
      setSelectionToolbar({
        context: nextContext,
        x: rect.left + rect.width / 2,
        y: fitsAbove
          ? rect.top - SELECTION_TOOLBAR_MARGIN
          : rect.bottom + SELECTION_TOOLBAR_MARGIN,
        placement: fitsAbove ? "top" : "bottom",
      });
    },
    [
      enableSidecarActions,
      sidecar,
      t.sidecar.selectionCrossesMessages,
      thread.isLoading,
    ],
  );

  const handleAddSelectionToConversation = useCallback(() => {
    if (!selectionToolbar) {
      return;
    }
    // On the sidecar surface, "add to conversation" targets the side chat's
    // own composer (activeReferences) rather than the main composer's quotes,
    // so the selected snippet is attached to the conversation the user is
    // actually reading.
    if (sidecarSurface) {
      sidecar?.openContext(selectionToolbar.context);
    } else {
      sidecar?.addContextToConversation(selectionToolbar.context);
    }
    window.getSelection()?.removeAllRanges();
    setSelectionToolbar(null);
  }, [selectionToolbar, sidecar, sidecarSurface]);

  const handleAskSelectionInSidecar = useCallback(() => {
    if (!selectionToolbar) {
      return;
    }
    sidecar?.openContext(selectionToolbar.context);
    window.getSelection()?.removeAllRanges();
    setSelectionToolbar(null);
  }, [selectionToolbar, sidecar]);

  const renderAssistantActions = useCallback(
    (
      messages: Message[],
      isStreaming: boolean,
      enableBranchForTurn: boolean,
    ) => {
      const lastAnswer = isStreaming
        ? undefined
        : [...messages].reverse().find((message) => message.type === "ai");
      const clipboardData =
        (lastAnswer && modelFailureText(lastAnswer, t.chatModels)) ??
        getAssistantTurnCopyData(messages, {
          isStreaming,
          copy: t.interruptedReply,
        });
      const actionTarget = [...messages]
        .reverse()
        .find((message) => message.type === "ai" && message.id);
      const assistantMessageIds = messages
        .filter((message) => message.type === "ai" && message.id)
        .map((message) => message.id)
        .filter((id): id is string => typeof id === "string");
      if (!canHover || (!clipboardData && !actionTarget)) {
        return null;
      }

      return (
        <div className="mt-2 flex justify-start gap-1 opacity-0 transition-opacity delay-200 duration-300 group-hover/assistant-turn:opacity-100 focus-within:opacity-100">
          {clipboardData && <CopyButton clipboardData={clipboardData} />}
          {enableBranchForTurn &&
            !isStreaming &&
            actionTarget?.id &&
            onBranchTurn && (
              <Tooltip content={t.common.branch}>
                <Button
                  aria-label={t.common.branch}
                  size="icon-sm"
                  type="button"
                  variant="ghost"
                  disabled={
                    !canBranch ||
                    replayActionBusy ||
                    branchingMessageId === actionTarget.id
                  }
                  onClick={() => {
                    const targetId = actionTarget.id;
                    if (!targetId) {
                      return;
                    }
                    setBranchingMessageId(targetId);
                    void Promise.resolve(
                      onBranchTurn(targetId, assistantMessageIds),
                    ).finally(() => {
                      setBranchingMessageId(null);
                    });
                  }}
                >
                  <GitBranchPlusIcon
                    className={cn(
                      "size-4",
                      branchingMessageId === actionTarget.id && "animate-pulse",
                    )}
                  />
                </Button>
              </Tooltip>
            )}
        </div>
      );
    },
    [
      branchingMessageId,
      canBranch,
      canHover,
      onBranchTurn,
      replayActionBusy,
      t.chatModels,
      t.interruptedReply,
      t.common.branch,
    ],
  );

  const latestAssistantIds = latestAssistantMessages.flatMap((message) =>
    message.type === "ai" && message.id ? [message.id] : [],
  );
  const latestReplyEditable =
    !thread.isLoading &&
    !replayActionBusy &&
    latestActionIndex >= 0 &&
    !someoneElsesGroups.has(latestActionIndex);
  const replyAgain =
    latestReplyEditable &&
    canRegenerate &&
    onRegenerateMessage &&
    latestHuman?.id &&
    latestAssistantTarget?.id &&
    !isSteeredRun(latestAssistantTarget) &&
    !latestAssistantIds.some((id) => copiedTurns.frozen.has(id))
      ? (restoreMore: boolean) => {
          const id = latestAssistantTarget.id!;
          const focusAfterRefusal = restoreMore
            ? () => setRefocusReplyMore({ threadId, messageId: id })
            : undefined;
          setRegeneratingMessageId(id);
          void Promise.resolve(
            onRegenerateMessage(id, latestAssistantIds, focusAfterRefusal),
          )
            .then((accepted) => {
              if (accepted === false) focusAfterRefusal?.();
            })
            .finally(() => setRegeneratingMessageId(null));
        }
      : undefined;
  useEffect(() => {
    if (!refocusReplyMore || !latestReplyEditable) return;
    const button = replyMoreRef.current;
    const active = document.activeElement;
    if (
      button &&
      refocusReplyMore.threadId === threadId &&
      refocusReplyMore.messageId === latestAssistantTarget?.id &&
      (active === document.body || active === button.closest('[role="region"]'))
    ) {
      // WebKit can fall back to the conversation region when the trigger
      // unmounts. Restore focus after its replacement is ready.
      button.focus({ preventScroll: true });
    }
    setRefocusReplyMore(null);
  }, [
    latestAssistantTarget?.id,
    latestReplyEditable,
    refocusReplyMore,
    threadId,
  ]);
  const replyEdit =
    latestReplyEditable &&
    canEdit &&
    onEditAndRegenerateMessage &&
    latestEditableHumanMessageId &&
    !copiedTurns.frozen.has(latestEditableHumanMessageId) &&
    latestEditableTurn &&
    !isSteeredRun(latestEditableTurn.humanMessage)
      ? () =>
          setEditRequest((previous) => ({
            id: latestEditableHumanMessageId,
            number: (previous?.number ?? 0) + 1,
          }))
      : undefined;
  const replyBranch =
    !thread.isLoading &&
    !replayActionBusy &&
    canBranch &&
    onBranchTurn &&
    latestAssistantTarget?.id &&
    latestActionIndex >= 0 &&
    latestHuman?.id
      ? () => {
          const id = latestAssistantTarget.id!;
          setBranchingMessageId(id);
          void Promise.resolve(onBranchTurn(id, latestAssistantIds)).finally(
            () => setBranchingMessageId(null),
          );
        }
      : undefined;

  const renderTokenUsage = useCallback(
    ({
      messages,
      turnUsageMessages,
      inlineDebug = true,
      debugMessageIds,
    }: {
      messages: Message[];
      turnUsageMessages?: Message[] | null;
      inlineDebug?: boolean;
      debugMessageIds?: string[];
    }) => {
      if (tokenUsageInlineMode === "per_turn") {
        return (
          <MessageTokenUsageList
            enabled={true}
            isLoading={thread.isLoading}
            messages={turnUsageMessages ?? []}
          />
        );
      }

      if (showTokenDebugSummaries && inlineDebug) {
        const messageIds = new Set(
          debugMessageIds ??
            messages
              .filter((message) => message.type === "ai")
              .map((message) => message.id)
              .filter((id): id is string => typeof id === "string"),
        );
        return (
          <MessageTokenUsageDebugList
            enabled={true}
            isLoading={thread.isLoading}
            steps={tokenDebugSteps.filter((step) =>
              messageIds.has(step.messageId),
            )}
          />
        );
      }

      return null;
    },
    [
      showTokenDebugSummaries,
      thread.isLoading,
      tokenDebugSteps,
      tokenUsageInlineMode,
    ],
  );

  const artifactPaths = useStableArtifactPaths(
    extractArtifactsFromThread(thread),
  );

  if (thread.isThreadLoading && messages.length === 0) {
    return <MessageListSkeleton />;
  }

  const renderPresentedFiles = (
    group: ThreadMessageGroup,
    groupIndex: number,
  ) => {
    const report = reportFileGroups.get(groupIndex);
    if (report) {
      return groupIndex === report.target ? (
        <ReportReplyFiles
          threadId={threadId}
          files={report.files}
          runtime={report.runtime}
          documents={reports.documents}
          pendingPaths={reports.pendingPaths}
          drafts={reportDrafts}
        />
      ) : null;
    }
    const files = new Set<string>();
    for (const message of group.messages) {
      if (!hasPresentFiles(message, group.messages)) continue;
      for (const file of extractPresentFilesFromMessage(
        message,
        group.messages,
      )) {
        files.add(file);
      }
    }
    return (
      <ArtifactFileList
        archiveDownloadsEnabled={archiveDownloadsEnabled && !thread.isLoading}
        files={[...files]}
        runId={artifactArchiveCandidatesByGroupIndex[groupIndex]?.runId}
        threadId={threadId}
      />
    );
  };

  const withRunDuration = (
    group: (typeof groupedMessages)[number],
    groupIndex: number,
    content: ReactNode,
  ) => {
    const persistedResults = runTurnResultsByGroupIndex[groupIndex] ?? [];
    const clientDuration =
      !thread.error && group.id
        ? clientDurationsByGroupId.get(`${threadId}:${group.id}`)
        : undefined;
    const displays =
      persistedResults.length > 0
        ? persistedResults.filter(
            (result) => !result.outcome || result.outcome === "finished",
          )
        : clientDuration !== undefined
          ? [
              {
                runId: `client:${group.id}`,
                durationSeconds: clientDuration,
              },
            ]
          : [];

    const webPageKeys = webPageLinksByGroupIndex.get(groupIndex);
    const links =
      agentTarget && webPageKeys && !isGroupLoading(groupIndex) ? (
        <WebPageLinks keys={webPageKeys} target={agentTarget} />
      ) : null;

    const additions = placed.before.get(groupIndex);
    const replyIssue =
      showReplyDetails &&
      !persistedResults.some((result) => result.outcome === "finished")
        ? (replyIssueByIndex.get(groupIndex) ??
          (persistedResults.some((result) => result.outcome === "stopped")
            ? "stopped"
            : undefined))
        : undefined;
    const latestReply = showReplyDetails && groupIndex === latestActionIndex;
    const stoppedBeforeThisReply =
      stoppedBeforeReply &&
      !thread.isLoading &&
      groupIndex === groupedMessages.length - 1 &&
      group.type === "human" &&
      stoppedBeforeReply.messageId === group.messages.at(-1)?.id;
    const line = group.messages.map(readLine).find(Boolean);
    if (
      !content &&
      !line &&
      !links &&
      (showReplyDetails || displays.length === 0) &&
      !additions &&
      !replyIssue &&
      !stoppedBeforeThisReply &&
      !latestReply &&
      groupIndex !== offerGroup
    ) {
      return null;
    }

    return (
      <div
        key={`duration-group:${group.id ?? groupIndex}`}
        className="flex w-full flex-col gap-2"
      >
        {additions && <ConversationNotices notices={additions} />}
        {line && (
          <p className="border-primary/30 text-muted-foreground border-s-[3px] ps-2.5 text-sm wrap-anywhere">
            {caption(line, t.chatModels)}
          </p>
        )}
        {content}
        {deferredFileGroups.placements.get(groupIndex)?.map((index) => (
          <div key={groupedMessages[index]?.id ?? index}>
            {renderPresentedFiles(groupedMessages[index]!, index)}
          </div>
        ))}
        {links}
        {stoppedBeforeThisReply && (
          <ReplyStatus
            issue="stoppedBeforeReply"
            again={stoppedBeforeReply.again}
          />
        )}
        {replyIssue && (
          <ReplyStatus
            issue={replyIssue}
            again={
              latestReply && replyAgain ? () => replyAgain(false) : undefined
            }
          />
        )}
        {latestReply && !replyIssue && (
          <ReplyActions
            text={latestReplyCopyText(latestAssistantMessages, t)}
            again={replyAgain && (() => replyAgain(true))}
            edit={replyEdit}
            branch={replyBranch}
            moreRef={replyMoreRef}
          />
        )}
        {!showReplyDetails &&
          displays.map((display) =>
            display.durationSeconds === undefined ? null : (
              <RunDuration
                key={display.runId}
                durationSeconds={display.durationSeconds}
              />
            ),
          )}
        {groupIndex === offerGroup && firstSynthOffer}
      </div>
    );
  };
  return (
    <ServiceNoticeMessages messages={messages}>
      <Conversation
        className={cn("flex size-full flex-col justify-center", className)}
        data-testid={testId}
        initial={initialScroll}
        resize={resizeScroll}
        targetScrollTop={(bottom, { scrollElement }) =>
          sentScroll.current.holding ? scrollElement.scrollTop : bottom
        }
      >
        <ConversationContent
          // Keep the focus outline inside the scroll pane on narrow screens.
          style={{ outlineOffset: -2 }}
          scrollClassName={showReplyDetails ? "min-h-0 flex-1" : undefined}
          className={cn(
            "mx-auto w-full",
            showReplyDetails
              ? "max-w-[720px] gap-3 pt-5"
              : "max-w-(--container-width-md) gap-8 pt-8",
          )}
        >
          <LoadMoreHistoryIndicator
            key={threadId}
            isLoading={isHistoryLoading}
            hasMore={hasMoreHistory}
            loadMore={loadMoreHistory}
          />
          <VirtualMessageList
            ref={virtualMessageListRef}
            groups={groupedMessages}
            compact={showReplyDetails}
            sentIndex={sentIndex}
            sentScroll={sentScroll}
            isLoading={thread.isLoading}
            onActiveGroupChange={
              conversationOutlineEnabled ? handleActiveGroupChange : undefined
            }
            renderGroup={(group, groupIndex) => {
              const turnUsageMessages =
                turnUsageMessagesByGroupIndex[groupIndex];
              const groupIsLoading = isGroupLoading(groupIndex);

              if (group.type === "human" || group.type === "assistant") {
                const workspaceChangeExclusions = reportFileGroups
                  .get(groupIndex)
                  ?.files.filter(isArtifactViewPath);
                return withRunDuration(
                  group,
                  groupIndex,
                  <div
                    data-assistant-turn={
                      group.type === "assistant" ? "" : undefined
                    }
                    className={cn(
                      "w-full",
                      group.type === "assistant" && "group/assistant-turn",
                    )}
                  >
                    {group.messages.map((msg) => {
                      const item = (
                        <>
                          <MessageListItem
                            message={msg}
                            noticeAnchor={
                              focusedNotice?.thread === threadId &&
                              focusedNotice.id === msg.id
                                ? noticeAnchor
                                : undefined
                            }
                            resend={
                              retryable &&
                              msg.id === retryable &&
                              !someoneElsesGroups.has(groupIndex) &&
                              !copiedTurns.frozen.has(retryable)
                                ? {
                                    busy: replayActionBusy || thread.isLoading,
                                    send: () => {
                                      setResending(retryable);
                                      setFocusedNotice({
                                        thread: threadId,
                                        id: retryable,
                                      });
                                      void onResendMessage(
                                        threadId,
                                        retryable,
                                      ).finally(() => setResending(undefined));
                                    },
                                  }
                                : undefined
                            }
                            taskFailure={taskFailures.get(
                              scheduledOrigin(msg)?.task_run_id ?? "",
                            )}
                            replyTables={showReplyDetails}
                            employeeConversation={showPackageOrigins}
                            synthReader={synthReader}
                            isLoading={
                              thread.isLoading &&
                              groupIndex === groupedMessages.length - 1
                            }
                            threadId={threadId}
                            artifactPaths={artifactPaths}
                            runId={
                              group.type === "assistant"
                                ? (msg as { run_id?: string }).run_id
                                : undefined
                            }
                            showCopyButton={
                              canHover && group.type !== "assistant"
                            }
                            showWorkspaceChanges={workspaceChangeAnchorGroupIndices.has(
                              groupIndex,
                            )}
                            workspaceChangeExclusions={
                              workspaceChangeExclusions
                            }
                            threadIsLoading={thread.isLoading}
                            canEdit={
                              group.type === "human" &&
                              !msg.additional_kwargs?.run_input_id &&
                              !isSteeredRun(msg) &&
                              Boolean(msg.id) &&
                              !copiedTurns.frozen.has(msg.id!) &&
                              msg.id === latestEditableHumanMessageId &&
                              !someoneElsesGroups.has(groupIndex) &&
                              canEdit &&
                              !replayActionBusy &&
                              Boolean(onEditAndRegenerateMessage)
                            }
                            isEditPending={editingMessageId === msg.id}
                            editRequest={
                              editRequest?.id === msg.id
                                ? editRequest?.number
                                : undefined
                            }
                            onEditAndRegenerate={
                              group.type === "human" &&
                              msg.id &&
                              !copiedTurns.frozen.has(msg.id) &&
                              onEditAndRegenerateMessage
                                ? async (replacementText) => {
                                    const targetId = msg.id;
                                    if (!targetId) {
                                      return false;
                                    }
                                    setEditingMessageId(targetId);
                                    try {
                                      return await onEditAndRegenerateMessage(
                                        targetId,
                                        replacementText,
                                      );
                                    } finally {
                                      setEditingMessageId(null);
                                    }
                                  }
                                : undefined
                            }
                          />
                          {msg.type === "human" &&
                            msg.additional_kwargs?.run_input_id &&
                            msg.additional_kwargs?.run_input_source ===
                              "user" && (
                              <p className="text-muted-foreground mt-1 text-right text-xs">
                                {t.composer.applied}
                              </p>
                            )}
                          {msg.id &&
                            msg.id === copiedTurns.last &&
                            copiedTurns.line}
                        </>
                      );

                      if (
                        group.type !== "assistant" ||
                        !enableSidecarActions ||
                        msg.type !== "ai"
                      ) {
                        return <div key={`${group.id}/${msg.id}`}>{item}</div>;
                      }

                      return (
                        <div
                          key={`${group.id}/${msg.id}`}
                          onMouseUp={(event) =>
                            handleAssistantTextSelection(
                              event,
                              msg,
                              groupIndex + 1,
                            )
                          }
                        >
                          {item}
                        </div>
                      );
                    })}
                    {group.type === "assistant" &&
                      (group.messages.some((message) =>
                        hasPresentFiles(message, group.messages),
                      ) ||
                        reportFileGroups.has(groupIndex)) &&
                      renderPresentedFiles(group, groupIndex)}
                    {renderTokenUsage({
                      messages: group.messages,
                      turnUsageMessages,
                    })}
                    {group.type === "assistant" &&
                      (!showReplyDetails ||
                        groupIndex < latestHumanGroupIndex) &&
                      renderAssistantActions(
                        group.messages,
                        isAssistantMessageGroupStreaming(
                          group.messages,
                          streamingMessages,
                        ),
                        group.id !== undefined &&
                          branchableAssistantGroupIds.has(group.id),
                      )}
                  </div>,
                );
              } else if (group.type === "assistant:caption") {
                return withRunDuration(group, groupIndex, null);
              } else if (group.type === "assistant:assignment-card") {
                const message = group.messages[0];
                const draft = message ? extractAssignmentCard(message) : null;
                return draft && agentTarget?.kind === "agent"
                  ? withRunDuration(
                      group,
                      groupIndex,
                      <AssignmentCard
                        draft={draft}
                        target={agentTarget}
                        synth={synth}
                        threadId={threadId}
                        confirm={givesAssignments}
                      />,
                    )
                  : null;
              } else if (group.type === "assistant:service-question") {
                const message = group.messages[0];
                const card = message ? readServiceQuestionCard(message) : null;
                return card
                  ? withRunDuration(
                      group,
                      groupIndex,
                      <ServiceQuestionCard
                        threadId={threadId}
                        card={card}
                        busy={thread.isLoading}
                        onAnswer={onSubmitHumanInput}
                      />,
                    )
                  : null;
              } else if (group.type === "assistant:clarification") {
                const message = group.messages[0];
                if (!message) {
                  return null;
                }

                const humanInputRequest = extractHumanInputRequest(message);
                if (humanInputRequest) {
                  const answeredResponse =
                    humanInputState.answeredResponses.get(
                      humanInputRequest.request_id,
                    ) ?? null;
                  const pending = pendingHumanInputRequestIds.has(
                    humanInputRequest.request_id,
                  );
                  return withRunDuration(
                    group,
                    groupIndex,
                    <div className="w-full">
                      <HumanInputCard
                        answeredResponse={answeredResponse}
                        showSubmitFailure={showReplyDetails}
                        disabled={
                          thread.isLoading ||
                          pending ||
                          Boolean(answeredResponse) ||
                          humanInputState.latestOpenRequestId !==
                            humanInputRequest.request_id ||
                          !onSubmitHumanInput
                        }
                        pending={pending}
                        request={humanInputRequest}
                        onSubmit={
                          onSubmitHumanInput
                            ? (response) =>
                                handleSubmitHumanInput(
                                  humanInputRequest,
                                  response,
                                )
                            : undefined
                        }
                      />
                      {renderTokenUsage({
                        messages: group.messages,
                        turnUsageMessages,
                      })}
                    </div>,
                  );
                }

                if (hasContent(message)) {
                  return withRunDuration(
                    group,
                    groupIndex,
                    <div className="w-full">
                      <MarkdownContent
                        className={
                          message.type === "ai" ? "theme-answer" : undefined
                        }
                        content={extractContentFromMessage(message)}
                        isLoading={thread.isLoading}
                      />
                      {renderTokenUsage({
                        messages: group.messages,
                        turnUsageMessages,
                      })}
                    </div>,
                  );
                }
                return withRunDuration(group, groupIndex, null);
              } else if (group.type === "assistant:imported-file") {
                const message = group.messages[0];
                const receipt = message && importedFileReceipt(message);
                return receipt
                  ? withRunDuration(
                      group,
                      groupIndex,
                      <p
                        data-testid="conversation-file-import-receipt"
                        className="text-muted-foreground text-sm break-words"
                      >
                        {t.inputBox.conversationReference.imported(
                          receipt.filename,
                          receipt.source_title?.trim()
                            ? receipt.source_title.trim()
                            : t.inputBox.conversationReference.untitled,
                          formatUploadSize(receipt.size),
                        )}
                      </p>,
                    )
                  : null;
              } else if (group.type === "assistant:present-files") {
                const message = group.messages[0];
                const prose =
                  message?.type === "ai" && hasContent(message)
                    ? extractContentFromMessage(message)
                    : undefined;
                const moved = deferredFileGroups.moved.has(groupIndex);
                const usage = renderTokenUsage({
                  messages: group.messages,
                  turnUsageMessages,
                });
                return withRunDuration(
                  group,
                  groupIndex,
                  moved && !prose && !usage ? null : (
                    <div className="w-full">
                      {prose && (
                        <MarkdownContent
                          content={prose}
                          replyTables={showReplyDetails}
                          isLoading={thread.isLoading}
                          className="theme-answer mb-4"
                        />
                      )}
                      {!moved && renderPresentedFiles(group, groupIndex)}
                      {usage}
                    </div>
                  ),
                );
              } else if (group.type === "assistant:subagent") {
                // Scope card state (including late backfill) to the dispatch.
                // Its message id survives the transition from live to history.
                const taskKey = (id: string) =>
                  subtaskDispatchKey(group.id ?? groupIndex, id);
                const tasks = new Set<Subtask>();
                let hasInterruptedReply = false;
                for (const message of group.messages) {
                  if (message.type === "ai") {
                    for (const toolCall of getToolCalls(message)) {
                      if (toolCall.name === "task") {
                        const taskId = toolCall.id;
                        if (!taskId) {
                          continue;
                        }
                        const status = derivePendingSubtaskStatus(
                          taskId,
                          group.messages,
                          groupIsLoading,
                        );
                        const task: Subtask = {
                          id: taskKey(taskId),
                          subagent_type:
                            stringArg(toolCall.args, "subagent_type") ?? "",
                          description: resolveSubtaskDescription(
                            stringArg(toolCall.args, "description"),
                            stringArg(toolCall.args, "prompt") ?? "",
                            t.subtasks.subtask,
                          ),
                          prompt: stringArg(toolCall.args, "prompt") ?? "",
                          status,
                          ...(status === "failed"
                            ? { error: t.subtasks.failed }
                            : {}),
                        };
                        updateSubtask(task);
                        tasks.add(task);
                      }
                    }
                  } else if (message.type === "tool") {
                    const taskId = message.tool_call_id;
                    // A pending receipt leaves the task running until its
                    // final result arrives in the same run. Writing two
                    // results in turn would change the card on every render.
                    if (
                      taskId &&
                      findSubtaskToolResult(taskId, group.messages) === message
                    ) {
                      const parsed = parseSubtaskResult(
                        extractTextFromMessage(message),
                        message.additional_kwargs,
                      );
                      if (parsed.stopReason === "model_stream_interrupted")
                        hasInterruptedReply = true;
                      updateSubtask({ id: taskKey(taskId), ...parsed });
                    }
                  }
                }

                const results: React.ReactNode[] = [];
                const subagentDebugMessageIds: string[] = [];
                if (tasks.size > 0) {
                  results.push(
                    <div
                      key="subtask-count"
                      className="text-muted-foreground pt-2 text-sm font-normal"
                    >
                      {hasInterruptedReply
                        ? t.subtasks.count(tasks.size)
                        : t.subtasks.executing(tasks.size)}
                    </div>,
                  );
                }
                for (const message of group.messages.filter(
                  (message) => message.type === "ai",
                )) {
                  if (hasReasoning(message)) {
                    results.push(
                      <MessageGroup
                        key={"thinking-group-" + message.id}
                        messages={[message]}
                        isLoading={groupIsLoading}
                        deferBrowserPreviews={thread.isLoading}
                        tokenDebugSteps={getTokenDebugStepsForMessages([
                          message,
                        ])}
                        showTokenDebugSummaries={showTokenDebugSummaries}
                      />,
                    );
                  } else if (message.id) {
                    subagentDebugMessageIds.push(message.id);
                  }
                  const taskIds = getToolCalls(message).flatMap((toolCall) =>
                    toolCall.name === "task" && toolCall.id
                      ? [toolCall.id]
                      : [],
                  );
                  for (const taskId of taskIds) {
                    results.push(
                      <SubtaskCard
                        key={taskKey(taskId)}
                        stateKey={taskKey(taskId)}
                        liveRunId={dispatchRuns.get(message.id ?? "")}
                        taskId={taskId}
                        threadId={threadId}
                        runId={getMessageRunId(message)}
                        sharedCall={sharedDispatches.has(
                          subtaskDispatchKey(message.id, taskId),
                        )}
                        isLoading={groupIsLoading}
                      />,
                    );
                  }
                }
                return withRunDuration(
                  group,
                  groupIndex,
                  <div className="relative z-1 flex flex-col gap-2">
                    {results}
                    {renderTokenUsage({
                      messages: group.messages,
                      turnUsageMessages,
                      debugMessageIds: subagentDebugMessageIds,
                    })}
                  </div>,
                );
              }
              return withRunDuration(
                group,
                groupIndex,
                <div className="w-full">
                  <MessageGroup
                    messages={group.messages}
                    replySteps={showReplyDetails}
                    isLoading={groupIsLoading}
                    deferBrowserPreviews={thread.isLoading}
                    threadId={threadId}
                    tokenDebugSteps={getTokenDebugStepsForMessages(
                      group.messages,
                    )}
                    showTokenDebugSummaries={showTokenDebugSummaries}
                  />
                  {renderTokenUsage({
                    messages: group.messages,
                    turnUsageMessages,
                    inlineDebug: false,
                  })}
                </div>,
              );
            }}
          />
          {placed.after.length > 0 && (
            <ConversationNotices notices={placed.after} />
          )}
          {thread.isLoading &&
            (showReplyDetails
              ? !replyIssues.some((issue) => issue.kind === "reconnecting")
              : !hasActiveAssistantText) && (
              <div className="w-full">
                <RunActivity
                  startTime={turnStartTime}
                  label={
                    showReplyDetails
                      ? runningToolStepHeading(messages, t.toolCalls)
                      : activityLabel
                  }
                  plain={showReplyDetails}
                />
              </div>
            )}
          <div ref={footer} style={{ height: `${paddingBottom}px` }} />
        </ConversationContent>
        {sentTurn ? (
          <SentMessageScroll
            onRelease={setReleasedTurn}
            turn={sentTurn}
            groupIndex={sentIndex}
            groupId={groupedMessages[sentIndex]?.id}
            loading={thread.isLoading}
            footer={footer}
            control={sentScroll}
            label={t.common.scrollToBottom}
            belowContent={showReplyDetails}
          />
        ) : (
          <ConversationScrollButton
            aria-label={t.common.scrollToBottom}
            className="z-10"
            belowContent={showReplyDetails}
          />
        )}
      </Conversation>
      {conversationOutlineEnabled && (
        <ConversationOutline
          chapters={chapters}
          activeChapterId={activeChapterId}
          onChapterSelect={handleChapterSelect}
        />
      )}
      {selectionToolbar && sidecar && (
        <div
          className={cn(
            "bg-popover text-popover-foreground border-border fixed z-50 flex -translate-x-1/2 items-center gap-1 rounded-full border p-1 shadow-lg",
            selectionToolbar.placement === "bottom"
              ? "translate-y-0"
              : "-translate-y-full",
          )}
          data-sidecar-selection-toolbar
          style={{ left: selectionToolbar.x, top: selectionToolbar.y }}
        >
          <Button
            className="h-8 rounded-full px-2.5 text-xs"
            size="sm"
            type="button"
            variant="ghost"
            onClick={handleAddSelectionToConversation}
            onMouseDown={(event) => event.preventDefault()}
          >
            <MessageCircleIcon className="size-3.5" />
            {t.sidecar.addToConversation}
          </Button>
          {!sidecarSurface && (
            <Button
              className="h-8 rounded-full px-2.5 text-xs"
              size="sm"
              type="button"
              variant="ghost"
              onClick={handleAskSelectionInSidecar}
              onMouseDown={(event) => event.preventDefault()}
            >
              <MessageSquarePlusIcon className="size-3.5" />
              {t.sidecar.askInSideChat}
            </Button>
          )}
          <Button
            aria-label={t.common.close}
            className="size-8 rounded-full"
            size="icon-sm"
            type="button"
            variant="ghost"
            onClick={clearSelectionToolbar}
            onMouseDown={(event) => event.preventDefault()}
          >
            <span aria-hidden="true">×</span>
          </Button>
        </div>
      )}
    </ServiceNoticeMessages>
  );
}
