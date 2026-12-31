"use client";

import { useQueryClient } from "@tanstack/react-query";
import { notFound, useRouter, useSearchParams } from "next/navigation";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";

import { type PromptInputMessage } from "@/components/ai-elements/prompt-input";
import {
  ConversationLoadNotice,
  useConversationLoad,
} from "@/components/workspace/chats/conversation-load";
import { GoalStatus } from "@/components/workspace/goal-status";
import {
  InputBox,
  type InputBoxSubmitOptions,
} from "@/components/workspace/input-box";
import { ThreadContext } from "@/components/workspace/messages/context";
import { usePersonName } from "@/components/workspace/person-name";
import {
  ScheduledTaskNoticeSlot,
  useScheduledTaskNoticeVisible,
} from "@/components/workspace/scheduled-task-notices";
import { SharedHistoryBoundary } from "@/components/workspace/shared-conversations/history";
import { SidecarProvider } from "@/components/workspace/sidecar/context";
import { ThreadRunInputs } from "@/components/workspace/thread-run-inputs";
import { TodoList } from "@/components/workspace/todo-list";
import { useActiveGoal } from "@/components/workspace/use-active-goal";
import { useConversationAttachments } from "@/core/agent-instances/conversation-attachments";
import {
  useConversationDetails,
  useConversationPeople,
} from "@/core/agent-instances/conversation-details";
import { additionsOf } from "@/core/agent-instances/conversation-notices";
import {
  conversationBranches,
  conversationIdentity,
  conversationSendBlock,
} from "@/core/agent-instances/conversation-presentation";
import {
  hasFinalAgentAnswer,
  operatorStopWithUnappliedAllow,
  useNewestAgentRun,
} from "@/core/agent-instances/newest-run";
import {
  agentBlock,
  canOfferFirstSynth,
  hasCeiling,
} from "@/core/agent-instances/presentation";
import { filesFull } from "@/core/agent-instances/refusals";
import { isOwner } from "@/core/agent-instances/synths";
import { useConversationSharing } from "@/core/artifacts/conversation-sharing";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBrowserControlEnabled,
  useRunInputsEnabled,
  useStorage,
  useBranding,
} from "@/core/features";
import { fileAreaNotice } from "@/core/file-areas/storage-state";
import { useI18n } from "@/core/i18n/hooks";
import {
  buildHumanInputResponseText,
  hasOpenHumanInputRequest,
  latestNetworkOutcome,
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { readerTextOfMessage } from "@/core/messages/model-failure";
import { isHiddenFromUIMessage } from "@/core/messages/utils";
import { useTokenCounts } from "@/core/models/token-counts";
import { useChatChoice } from "@/core/models/use-chat-choice";
import { useNotification } from "@/core/notification/hooks";
import { useThreadSettings } from "@/core/settings";
import { subagentBatchesKey } from "@/core/subagent-batches";
import type { AgentTarget } from "@/core/telegram-bots/web-pages";
import { useFirstReply } from "@/core/threads/first-reply";
import { useFirstSynthOffer } from "@/core/threads/first-synth-offer";
import {
  useBranchThread,
  useThreadMetadata,
  useThreadStream,
} from "@/core/threads/hooks";
import { env } from "@/env";
import { cn } from "@/lib/utils";

import { useCardUploads } from "../instances/use-card-uploads";

import { branchRefusal } from "./branch-refusal";
import { ChatBox } from "./chat-box";
import { ChatHeaderFrame, NewChatHeader } from "./chat-header-frame";
import { ConversationFilesContext } from "./conversation-files";
import { FilesStateNotice } from "./files-state-notice";
import { FirstSynthOffer } from "./first-synth-offer";
import { useSynthParts } from "./synth-parts";
import { useSpecificChatMode } from "./use-chat-mode";
import { useConversationStop } from "./use-conversation-stop";
import { usePrewarmWorkspace } from "./use-prewarm-workspace";
import { useThreadChat } from "./use-thread-chat";

const ConversationHeader = lazy(() =>
  import("./conversation-header").then(({ ConversationHeader }) => ({
    default: ConversationHeader,
  })),
);

const MessageList = lazy(() =>
  import("@/components/workspace/messages/message-list").then(
    ({ MessageList }) => ({
      default: MessageList,
    }),
  ),
);

export default function ChatPage() {
  const { t } = useI18n();
  const showScheduledTaskNotice = useScheduledTaskNoticeVisible();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const runInputsEnabled = useRunInputsEnabled(!!user);
  const locallyCreated = useRef<string | null>(null);
  const [batchNoticeContainer, setBatchNoticeContainer] =
    useState<HTMLDivElement | null>(null);
  const feature = useAgentInstances();
  const router = useRouter();
  const { threadId, setThreadId, isNewThread, setIsNewThread, isMock } =
    useThreadChat();
  const pausedNoticeId = useId();
  const [prefilled, setPrefilled] = useState<{
    thread: string;
    value: string;
  } | null>(null);
  const [composerFocus, setComposerFocus] = useState<string | null>(null);
  const onPrefilled = useCallback(
    (value: string) => {
      setPrefilled({ thread: threadId, value });
      setComposerFocus(threadId);
    },
    [threadId],
  );
  const focusComposer = useCallback(
    () => setComposerFocus(threadId),
    [threadId],
  );
  const finishComposerFocus = useCallback(
    () =>
      setComposerFocus((current) => (current === threadId ? null : current)),
    [threadId],
  );
  const [welcomePeople, setWelcomePeople] = useState<string | null>(null);
  const welcomePeopleOpener = useRef<HTMLElement>(null);
  function openWelcomePeople(opener: HTMLButtonElement) {
    welcomePeopleOpener.current = opener;
    setWelcomePeople(threadId);
  }
  useConversationSharing(threadId, !isNewThread && !isMock);
  // A new thread's sandbox starts building the moment the page opens, so the
  // first turn does not pay the cold start while the person watches.
  usePrewarmWorkspace({ threadId, enabled: isNewThread && !isMock });
  // `isNewThread` tracks whether the backend has the thread yet — gates the
  // SDK's history fetch (see issue #2746).  `isWelcomeMode` is the visual
  // welcome layout (centered input, hero, quick actions); we flip it to false
  // the moment the user submits so the UI animates immediately, even though
  // `isNewThread` stays true until the backend actually creates the thread.
  const [isWelcomeMode, setIsWelcomeMode] = useState(isNewThread);
  const isSkillMode = useSearchParams().get("mode") === "skill";
  const { isNewPerson, isRead } = useFirstReply(
    isMock ? undefined : user?.id,
    isWelcomeMode,
  );
  const [settings, setSettings] = useThreadSettings(threadId);
  const chatChoice = useChatChoice(threadId, {
    isNew: isNewThread,
    isOff: isMock,
  });
  const chatContext = useMemo(
    () => ({ ...settings.context, ...chatChoice?.context }),
    [settings.context, chatChoice?.context],
  );
  const { enabled: browserControlEnabled } = useBrowserControlEnabled();
  const storage = useStorage();
  const branding = useBranding();
  const tokenUsageInlineMode = useTokenCounts();
  const threadMetadata = useThreadMetadata(threadId, {
    enabled: !isNewThread && !isMock,
    isMock,
  });
  const identity = conversationIdentity({
    threadId,
    isNew: isNewThread,
    isMock,
    createdHere: locallyCreated.current,
    row: threadMetadata.data,
    rowKnown: threadMetadata.isSuccess && !threadMetadata.isError,
  });
  const binding = identity.agent;
  const legacyCapabilities = identity.legacyCapabilities;
  const ordinaryOwnedChat =
    !isNewThread &&
    !isMock &&
    legacyCapabilities &&
    !binding &&
    !threadMetadata.data?.metadata?.agent_name &&
    !!user &&
    (locallyCreated.current === threadId ||
      threadMetadata.data?.owner_user_id === user.id);
  const lead = useFirstSynthOffer(
    user?.id,
    threadId,
    ordinaryOwnedChat && canOfferFirstSynth(feature, user?.permissions),
  );
  const branchThread = useBranchThread();
  const [composerMounted, setComposerMounted] = useState(false);
  useSpecificChatMode();

  useLayoutEffect(() => {
    setComposerMounted(true);
  }, []);

  // Keep welcome layout in sync when navigating between threads (sidebar
  // clicks, "new chat" button).  Submitting in /chats/new flips the layout
  // via onSend below — `isNewThread` stays true until onStart, so this effect
  // is harmless during the submit transition.
  useEffect(() => {
    setIsWelcomeMode(isNewThread);
  }, [isNewThread]);

  const { showNotification } = useNotification();
  const stopCallbacks = useRef<{ clear: () => void } | null>(null);
  const newestRunCallbacks = useRef<Pick<
    ReturnType<typeof useNewestAgentRun>,
    "sent" | "admitted"
  > | null>(null);

  const {
    thread,
    sentTurn,
    sendMessage,
    resendMessage,
    composerSendFailure,
    clearComposerSendFailure,
    regenerateMessage,
    editAndRegenerateMessage,
    isUploading,
    isHistoryLoading,
    historyLoadFailed,
    replyIssues,
    stoppedBeforeReply,
    messageTimes,
    hasMoreHistory,
    loadMoreHistory,
    runRefusal,
    agentRunRefusal,
    refusedNetworkRequests,
    networkOutcomes,
    sendInput,
    isSendingRunInput,
    runInputs,
    canSendInput,
    canSteerInput,
    activeRunId,
    activeRunStartedAt,
  } = useThreadStream({
    replyInInterface: true,
    firstReplyAccount: user?.id,
    inlineSendFailures: true,
    conversationView: true,
    threadId: isNewThread ? undefined : threadId,
    displayThreadId: threadId,
    agentInstanceId: binding?.id,
    context: chatContext,
    isMock,
    runInputs: runInputsEnabled && user?.id ? { account: user.id } : null,
    // onSend only animates the UI; do NOT flip `isNewThread` here — the
    // LangGraph SDK eagerly fetches /history the moment it receives a
    // thread id and assumes the thread exists on the backend (issue #2746).
    onSend: () => {
      newestRunCallbacks.current?.sent();
      stopCallbacks.current?.clear();
      setIsWelcomeMode(false);
    },
    onAdmitted: (createdThreadId, runId, choice) => {
      newestRunCallbacks.current?.admitted(createdThreadId, runId);
      chatChoice?.admitted(createdThreadId, choice);
    },
    onStart: (createdThreadId) => {
      if (isNewThread) locallyCreated.current = createdThreadId;
      // ! Important: Never use next.js router for navigation in this case, otherwise it will cause the thread to re-mount and lose all states. Use native history API instead.
      history.replaceState(null, "", `/workspace/chats/${createdThreadId}`);
      setThreadId(createdThreadId);
      setIsNewThread(false);
    },
    onFinish: (state) => {
      if (binding) {
        void queryClient.invalidateQueries({
          queryKey: subagentBatchesKey(threadId),
        });
      }
      if (document.hidden || !document.hasFocus()) {
        let body = "Conversation finished";
        const lastMessage = state.messages.at(-1);
        if (lastMessage) {
          const textContent = readerTextOfMessage(lastMessage, t.chatModels);
          if (textContent) {
            body =
              textContent.length > 200
                ? textContent.substring(0, 200) + "..."
                : textContent;
          }
        }
        showNotification(state.title, { body });
      }
    },
  });

  const resident = useConversationDetails(binding?.id ?? null, {
    enabled: feature.known && feature.enabled && !!binding,
    refreshKey: `${thread.isLoading}:${agentRunRefusal?.sequence ?? 0}`,
    fullRefusal:
      agentRunRefusal?.refusal.reason === "files-full"
        ? agentRunRefusal.sequence
        : null,
  });
  const parts = useSynthParts(!!binding);
  const instance = parts ? resident.detail : null;
  // One person exchanged for another leaves the count, so the line that names
  // them is told to read again.
  const [sharingChanges, setSharingChanges] = useState(0);
  const sharingChanged = () => {
    setSharingChanges((count) => count + 1);
    void resident.refresh();
  };
  const agentTarget: AgentTarget | undefined = instance
    ? {
        kind: "agent",
        id: instance.id,
        name: instance.name,
        access: instance.access,
      }
    : binding
      ? undefined
      : { kind: "chat" };
  const people = useConversationPeople(
    binding?.id ?? null,
    threadId,
    feature.known && feature.enabled && !!binding && !isMock,
  );
  const stop = useConversationStop({
    threadId,
    binding,
    detail: instance,
    kind: people.kind,
    legacy: legacyCapabilities,
    streaming: thread.isLoading,
    stopStream: () => thread.stop(),
  });
  stopCallbacks.current = stop;
  const newestRun = useNewestAgentRun({
    threadId,
    enabled: !!binding && !isMock,
    streaming: thread.isLoading,
    finalAnswer: hasFinalAgentAnswer(thread.messages),
  });
  newestRunCallbacks.current = newestRun;
  const cardOutcome =
    binding &&
    latestNetworkOutcome(
      thread.messages,
      networkOutcomes,
      isHiddenFromUIMessage,
    );
  const ending =
    newestRun.notice?.kind === "refusal"
      ? newestRun.notice.refusal.reason
      : undefined;
  const stoppedNetworkAnswer =
    ending === "network-allow-unapplied" ||
    ending === "network-request-expired";
  const showApprovalGuidance = operatorStopWithUnappliedAllow(
    agentRunRefusal?.refusal,
    cardOutcome,
    ending,
  );
  const refusedChoice =
    agentRunRefusal?.refusal.reason === "network-request-expired" ||
    agentRunRefusal?.refusal.reason === "network-allow-unapplied";
  const ownerName = usePersonName(instance?.owner_id ?? "", true);
  const reader = {
    name: binding?.name ?? "",
    isOwner: instance !== null && isOwner(instance),
    owner: instance?.owner_id === null ? null : (ownerName ?? "…"),
  };
  const sendBlock = binding
    ? conversationSendBlock({
        binding,
        detail: instance,
        feature,
        detailStatus: parts ? resident.status : "loading",
        pendingLifecycle: resident.pending,
        kind: people.kind,
        left: people.left,
        filesFull: resident.filesFull,
      })
    : legacyCapabilities
      ? null
      : "loading";
  const agentDisabled = !legacyCapabilities && sendBlock !== null;
  const mayAttachToSynth =
    !!binding &&
    hasCeiling(user?.permissions, "agents:write") &&
    hasCeiling(user?.permissions, "threads:write");
  // Where something was missing on this visit, the card stays to say that all is there.
  const missingIn = useRef<string | null>(null);
  useEffect(() => {
    missingIn.current = null;
  }, [threadId]);
  const cardUploads = useCardUploads(instance, () => void resident.refresh());
  const attachedFiles = useConversationAttachments({
    instanceId: binding?.id ?? null,
    homeScope: instance?.home_id
      ? `${instance.home_id}:${instance.home_generation ?? instance.generation}`
      : undefined,
    threadId,
    enabled: mayAttachToSynth && !agentDisabled,
    deferUploads: (canSendInput && thread.isLoading) || isSendingRunInput,
    changed: () => {
      void resident.refresh();
    },
  });
  const jobCard = feature.start === true &&
    binding &&
    parts &&
    instance?.job && (
      <parts.JobCard
        key={`${user?.id}:${threadId}:${instance.id}`}
        synth={instance}
        reader={reader}
        threadId={threadId}
        messages={thread.messages}
        saved={attachedFiles.restored}
        unsaved={attachedFiles.unsavedPartIds}
        held={attachedFiles.heldPartIds}
        uploading={attachedFiles.uploading}
        canAttach={mayAttachToSynth && !agentDisabled}
        refresh={() => void resident.refresh()}
        missingIn={missingIn}
        hidden={focusComposer}
        uploads={cardUploads}
      />
    );
  const withdrawn =
    !!binding && (resident.status === "not-found" || people.left);
  const fileSentence = withdrawn ? t.synths.conversation.unavailable : null;
  const fileLocked =
    !legacyCapabilities && (!binding || !instance || withdrawn);
  const availability = instance ? agentBlock(instance, feature) : null;
  const paused = sendBlock === "suspended" || sendBlock === "changing";
  const sendNotice =
    binding && sendBlock && !paused ? (
      sendBlock === "withdrawn" ? (
        t.synths.conversation.unavailable
      ) : sendBlock === "assignment" ? (
        t.synths.conversation.assignment
      ) : sendBlock === "files-full" ? (
        filesFull(t, reader)
      ) : sendBlock === "model-off" ? (
        t.sidebar.synthsUnavailable
      ) : sendBlock === "loading" ? null : parts && instance && availability ? (
        <parts.AgentAvailabilityNotice
          instance={instance}
          block={availability}
        />
      ) : (
        t.agentInstances.operationError
      )
    ) : null;
  const hasThreadMessages = thread.messages.length > 0;
  const firstConversationFull =
    runRefusal?.newThread === true &&
    runRefusal.phase === "send" &&
    runRefusal.refusal.code === "files-full";
  const fileNotice =
    legacyCapabilities && !isMock
      ? firstConversationFull
        ? runRefusal.refusal
        : fileAreaNotice(
            storage,
            runRefusal?.phase === "send" &&
              !(
                storage.known &&
                storage.dataUpdatedAt > (runRefusal.storageObservedAt ?? 0)
              )
              ? runRefusal.refusal
              : null,
            "chat",
          )
      : null;
  const filesUnavailable = fileNotice?.code === "storage-unavailable";

  const conversationLoad = useConversationLoad(
    isNewThread || isMock ? null : threadId,
    {
      failed:
        threadMetadata.isError ||
        historyLoadFailed ||
        (!!thread.error && !thread.history?.length && !thread.messages.length),
      pending:
        threadMetadata.isLoading || thread.isThreadLoading || isHistoryLoading,
    },
  );
  const handleSubmit = useCallback(
    (message: PromptInputMessage, options?: InputBoxSubmitOptions) => {
      if (binding) {
        if (agentDisabled || attachedFiles.uploading)
          return Promise.reject(
            new Error("Conversation is not ready to send."),
          );
        const capture = attachedFiles.capture();
        const savedFiles = Array.from(
          new Map(
            [...capture.files, ...(options?.savedFiles ?? [])].map((file) => [
              file.path,
              file,
            ]),
          ).values(),
        );
        return sendMessage(threadId, { ...message, files: [] }, undefined, {
          ...options,
          keepSentMessageInView: true,
          savedFiles,
          additionalKwargs: { ...options?.additionalKwargs, files: savedFiles },
          onSent: () => {
            capture.admitted();
            options?.onSent?.();
          },
        });
      }
      if (!legacyCapabilities)
        return Promise.reject(
          new Error("Conversation binding is not available."),
        );
      // PromptInput preserves both text and files for a rejected admission,
      // and clears only the captured submission after the server admits it.
      return sendMessage(threadId, message, undefined, {
        ...options,
        keepSentMessageInView: true,
      });
    },
    [
      sendMessage,
      threadId,
      binding,
      agentDisabled,
      attachedFiles,
      legacyCapabilities,
    ],
  );
  const handleSubmitHumanInput = useCallback(
    async (request: HumanInputRequest, response: HumanInputResponse) => {
      let sent = false;
      await sendMessage(
        threadId,
        {
          text: buildHumanInputResponseText(request, response),
          files: [],
        },
        undefined,
        {
          callerReportsAdmissionFailure: true,
          additionalKwargs: {
            hide_from_ui: true,
            human_input_response: response,
          },
          onSent: () => {
            sent = true;
          },
        },
      );
      return sent;
    },
    [sendMessage, threadId],
  );
  const handleRegenerate = useCallback(
    (
      messageId: string,
      supersededMessageIds: string[],
      onAdmissionRefused?: () => void,
    ) =>
      regenerateMessage(
        threadId,
        messageId,
        supersededMessageIds,
        onAdmissionRefused,
      ),
    [regenerateMessage, threadId],
  );
  const handleEditAndRegenerate = useCallback(
    (messageId: string, replacementText: string) =>
      editAndRegenerateMessage(threadId, messageId, replacementText),
    [editAndRegenerateMessage, threadId],
  );
  const handleBranchTurn = useCallback(
    async (messageId: string, messageIds: string[]) => {
      if (
        isNewThread ||
        isMock ||
        env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
      ) {
        return;
      }

      try {
        const response = await branchThread.mutateAsync({
          threadId,
          messageId,
          messageIds,
        });
        toast.success(t.conversation.branchCreated);
        router.push(`/workspace/chats/${response.thread_id}`);
      } catch (error) {
        toast.error(
          binding
            ? branchRefusal(t, error, reader)
            : error instanceof Error
              ? error.message
              : t.conversation.branchFailed,
        );
      }
    },
    // The refusal's reader is read when the refusal arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [branchThread, isMock, isNewThread, router, t, threadId, binding],
  );
  const synthConversation = !!binding && !isMock;
  const notices = useMemo(
    () => additionsOf(people.people ?? []),
    [people.people],
  );
  const participantIds = useMemo(
    () => people.people?.map((person) => person.user_id),
    [people.people],
  );

  const hasTodos = (thread.values.todos?.length ?? 0) > 0;
  const browserEnabled =
    !isNewThread && !isMock && browserControlEnabled && legacyCapabilities;
  const { activeGoal, hasGoal, setLocalGoal } = useActiveGoal(
    threadId,
    thread.values.goal,
  );
  const hasOpenHumanInputCard = useMemo(
    () =>
      hasOpenHumanInputRequest(
        thread.messages,
        (message) => !isHiddenFromUIMessage(message),
      ),
    [thread.messages],
  );

  if (
    !isNewThread &&
    !isMock &&
    threadMetadata.data === null &&
    !hasThreadMessages &&
    !isHistoryLoading
  )
    notFound();

  return (
    <ConversationFilesContext.Provider
      value={{
        locked: fileLocked,
        sentence: fileSentence,
        agent: binding,
        detail: instance,
        providerLabel: branding.providerLabel,
        supportURL: branding.supportURL,
        refusedNetworkRequests,
        networkOutcomes,
      }}
    >
      <ThreadContext.Provider value={{ thread, isMock }}>
        <SidecarProvider
          parentThreadId={threadId}
          context={chatContext}
          chatChoice={chatChoice}
          isMock={isMock}
          enabled={legacyCapabilities}
        >
          <ChatBox
            threadId={threadId}
            browserEnabled={browserEnabled}
            initialNewChat={isNewThread}
          >
            <div className="relative flex size-full min-h-0 flex-col">
              {binding && parts && (
                <parts.ConversationFileDropHint
                  key={`${threadId}:${binding.id}`}
                  name={binding.name}
                  enabled={!agentDisabled && !isMock}
                />
              )}
              {isNewThread && !binding ? (
                <NewChatHeader isMock={isMock} />
              ) : (
                <Suspense fallback={<ChatHeaderFrame isMock={isMock} />}>
                  <ConversationHeader
                    key={threadId}
                    threadId={threadId}
                    metadata={threadMetadata.data}
                    isNew={isNewThread}
                    legacyCapabilities={legacyCapabilities}
                    browserEnabled={browserEnabled}
                    binding={binding}
                    synth={instance}
                    people={people.people}
                    kind={people.kind}
                    requesterId={people.requesterId}
                    refreshPeople={() => void people.refresh()}
                    refreshSynth={sharingChanged}
                    reader={withdrawn ? undefined : reader}
                    refreshFiles={() => void resident.refresh()}
                    batchNoticeContainer={batchNoticeContainer}
                    synthWorking={
                      !!instance &&
                      (thread.isLoading
                        ? people.kind !== "assignment" &&
                          instance.activity.assignments.length > 0
                        : instance.working)
                    }
                    synthSettings={
                      !isMock &&
                      feature.connections === true &&
                      parts &&
                      instance?.status === "active" ? (
                        <parts.ConnectionDisclosure
                          key={instance.id}
                          instance={instance}
                        />
                      ) : null
                    }
                  />
                </Suspense>
              )}
              <div
                className={cn(
                  "flex min-h-0 max-w-full grow flex-col",
                  // Where even the message box doesn't fit, its end is reached
                  // by scrolling.
                  !isWelcomeMode && "overflow-x-clip overflow-y-auto",
                )}
              >
                {conversationLoad === "failed" ? (
                  <>
                    <ConversationLoadNotice />
                    {showScheduledTaskNotice && <ScheduledTaskNoticeSlot />}
                  </>
                ) : (
                  <>
                    <div
                      className={cn(
                        "flex min-h-0 flex-1 justify-center",
                        isWelcomeMode && "hidden",
                      )}
                    >
                      {!isWelcomeMode &&
                        (binding && !hasThreadMessages && !isHistoryLoading ? (
                          parts && (
                            <parts.AgentWelcome
                              key={`${user?.id}:${threadId}:${binding.id}`}
                              binding={binding}
                              detail={instance}
                              threadId={threadId}
                              canAddPeople={
                                people.kind === "conversation" &&
                                !!people.people &&
                                hasCeiling(user?.permissions, "threads:write")
                              }
                              onAddPeople={openWelcomePeople}
                              onPrefilled={onPrefilled}
                              refreshSynth={sharingChanged}
                              card={jobCard}
                            />
                          )
                        ) : (
                          <SharedHistoryBoundary
                            thread={threadId}
                            messages={thread.messages}
                            agent={binding}
                          >
                            <Suspense
                              fallback={
                                <div
                                  className="w-full max-w-[720px] overflow-auto px-4 py-3"
                                  aria-label={t.common.conversation}
                                >
                                  {thread.messages.flatMap((message, index) => {
                                    if (
                                      (message.type !== "human" &&
                                        message.type !== "ai") ||
                                      isHiddenFromUIMessage(message)
                                    )
                                      return [];
                                    const text = readerTextOfMessage(
                                      message,
                                      t.chatModels,
                                    );
                                    return text
                                      ? [
                                          <p
                                            className="my-3 break-words whitespace-pre-wrap"
                                            key={message.id ?? index}
                                          >
                                            {text}
                                          </p>,
                                        ]
                                      : [];
                                  })}
                                </div>
                              }
                            >
                              <MessageList
                                sentTurn={sentTurn}
                                tail={jobCard}
                                firstSynthOffer={
                                  lead.visible && (
                                    <FirstSynthOffer
                                      start={feature.start}
                                      create={() => {
                                        if (lead.rememberAnswer())
                                          router.push("/workspace/synths/new");
                                      }}
                                      dismiss={() => {
                                        if (lead.rememberAnswer())
                                          focusComposer();
                                      }}
                                    />
                                  )
                                }
                                activeRunId={activeRunId}
                                activeRunStartedAt={activeRunStartedAt}
                                agentTarget={agentTarget}
                                synth={synthConversation ? instance : null}
                                givesAssignments={
                                  people.kind === "conversation" && !withdrawn
                                }
                                showPackageOrigins={
                                  !isMock && agentTarget?.kind === "agent"
                                }
                                archiveDownloadsEnabled={
                                  legacyCapabilities &&
                                  (isNewThread ||
                                    isMock ||
                                    threadMetadata.data != null)
                                }
                                className="size-full"
                                testId="main-message-list"
                                threadId={threadId}
                                thread={thread}
                                enableConversationOutline
                                replyIssues={replyIssues}
                                stoppedBeforeReply={stoppedBeforeReply}
                                hasMoreHistory={hasMoreHistory}
                                loadMoreHistory={loadMoreHistory}
                                isHistoryLoading={isHistoryLoading}
                                tokenUsageInlineMode={tokenUsageInlineMode}
                                canRegenerate={
                                  !cardOutcome &&
                                  !stoppedNetworkAnswer &&
                                  !refusedChoice &&
                                  !isNewThread &&
                                  !isMock &&
                                  env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !==
                                    "true" &&
                                  !isUploading &&
                                  !thread.isLoading
                                }
                                onRegenerateMessage={handleRegenerate}
                                onResendMessage={
                                  !isNewThread &&
                                  !isMock &&
                                  env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !==
                                    "true" &&
                                  (legacyCapabilities ||
                                    (binding &&
                                      !agentDisabled &&
                                      !attachedFiles.uploading))
                                    ? resendMessage
                                    : undefined
                                }
                                canEdit={
                                  !isNewThread &&
                                  !isMock &&
                                  env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !==
                                    "true" &&
                                  !isUploading &&
                                  !thread.isLoading &&
                                  !branchThread.isPending &&
                                  !hasGoal &&
                                  !hasOpenHumanInputCard
                                }
                                onEditAndRegenerateMessage={
                                  handleEditAndRegenerate
                                }
                                onSubmitHumanInput={
                                  isMock ||
                                  agentDisabled ||
                                  env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                                    ? undefined
                                    : handleSubmitHumanInput
                                }
                                synthReader={
                                  synthConversation
                                    ? (user?.id ?? "")
                                    : undefined
                                }
                                notices={notices}
                                messageTimes={messageTimes}
                                canBranch={
                                  !isNewThread &&
                                  !isMock &&
                                  env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !==
                                    "true" &&
                                  !isUploading &&
                                  !thread.isLoading &&
                                  !branchThread.isPending
                                }
                                onBranchTurn={
                                  conversationBranches(
                                    binding,
                                    people.kind,
                                    sendBlock,
                                  )
                                    ? handleBranchTurn
                                    : undefined
                                }
                              />
                            </Suspense>
                          </SharedHistoryBoundary>
                        ))}
                    </div>
                    <div
                      className={cn(
                        "right-0 bottom-0 left-0 z-30 flex justify-center px-3 sm:px-4",
                        "relative",
                        isWelcomeMode ? "min-h-0 flex-1 pb-2" : "shrink-0 pb-4",
                      )}
                    >
                      <div
                        className={cn(
                          "relative w-full max-w-[720px]",
                          isWelcomeMode && "flex flex-col",
                        )}
                      >
                        {(hasGoal || hasTodos) && (
                          <div
                            className={cn(
                              "right-0 left-0 z-0",
                              isWelcomeMode ? "absolute -top-4" : "relative",
                            )}
                          >
                            <div
                              className={cn(
                                "right-0 bottom-0 left-0 flex flex-col",
                                isWelcomeMode ? "absolute" : "relative",
                              )}
                            >
                              {activeGoal && <GoalStatus goal={activeGoal} />}
                              {hasTodos && (
                                <TodoList
                                  className="bg-background/5"
                                  todos={thread.values.todos ?? []}
                                  hidden={false}
                                />
                              )}
                            </div>
                          </div>
                        )}
                        {composerMounted || isWelcomeMode ? (
                          <>
                            {binding && <div ref={setBatchNoticeContainer} />}
                            {sendNotice && <div role="alert">{sendNotice}</div>}
                            {stop.message && (
                              <div role="alert">{stop.message}</div>
                            )}
                            {binding &&
                              parts &&
                              agentRunRefusal &&
                              !showApprovalGuidance &&
                              !(
                                refusedChoice &&
                                (agentRunRefusal.requestId ?? cardOutcome)
                              ) &&
                              agentRunRefusal.refusal.reason !== "files-full" &&
                              sendBlock !== "files-full" && (
                                <parts.InstanceRunNotice
                                  binding={binding}
                                  detail={instance}
                                  refusal={agentRunRefusal.refusal}
                                />
                              )}
                            {binding &&
                              parts &&
                              (!agentRunRefusal || showApprovalGuidance) &&
                              newestRun.notice &&
                              !(cardOutcome && stoppedNetworkAnswer) &&
                              (newestRun.notice.kind !== "refusal" ||
                                newestRun.notice.refusal.reason !==
                                  "files-full" ||
                                (sendBlock !== "files-full" &&
                                  instance?.home?.files_full === undefined)) &&
                              (newestRun.notice.kind === "service" ? (
                                <p role="alert">
                                  {t.agentInstances.interruptedByService}
                                </p>
                              ) : (
                                <parts.InstanceRunNotice
                                  binding={binding}
                                  detail={instance}
                                  refusal={newestRun.notice.refusal}
                                />
                              ))}
                            {/* Files not read about yet are not files that are not there. */}
                            {composerMounted &&
                              fileNotice &&
                              (storage.isRead || runRefusal) && (
                                <FilesStateNotice
                                  refusal={fileNotice}
                                  area="chat"
                                />
                              )}
                            <ThreadRunInputs
                              account={user?.id}
                              inputs={runInputs}
                              messages={thread.messages}
                              threadId={
                                isNewThread || isMock ? undefined : threadId
                              }
                              isRunning={thread.isLoading}
                            />
                            {binding && parts && (
                              <parts.PausedSynthNotice
                                key={threadId}
                                id={pausedNoticeId}
                                reader={reader}
                                visible={paused}
                                changing={sendBlock === "changing"}
                                instance={instance}
                                operations={resident.operations}
                                refresh={async () => {
                                  await resident.refresh();
                                }}
                                onResumed={focusComposer}
                              />
                            )}
                            {prefilled?.thread === threadId &&
                              parts &&
                              !hasThreadMessages && (
                                <parts.PrefilledMessageNotice
                                  value={prefilled.value}
                                />
                              )}
                            <InputBox
                              messageDescription={
                                paused ? pausedNoticeId : undefined
                              }
                              onReadyFocus={
                                composerFocus === threadId
                                  ? finishComposerFocus
                                  : undefined
                              }
                              replyIssues={replyIssues}
                              sendFailure={composerSendFailure}
                              clearSendFailure={clearComposerSendFailure}
                              allowTranscription={legacyCapabilities}
                              allowStop={stop.allowed}
                              stopDisabled={stop.busy}
                              allowAttachments={
                                legacyCapabilities || mayAttachToSynth
                              }
                              conversationFilePicker={
                                legacyCapabilities ||
                                (mayAttachToSynth &&
                                  !!instance &&
                                  !agentDisabled)
                              }
                              attachmentsUnavailable={filesUnavailable}
                              storageRefusal={runRefusal}
                              agentRefusal={agentRunRefusal}
                              agentFiles={
                                binding
                                  ? {
                                      name: binding.name,
                                      id: binding.id,
                                      known: !!instance,
                                      private: instance?.sharing === "private",
                                      people: participantIds,
                                      homeScope: JSON.stringify([
                                        instance?.home_id,
                                        instance?.home_generation ??
                                          instance?.generation,
                                        instance?.access,
                                      ]),
                                      uploading: attachedFiles.uploading,
                                      restoredBytes:
                                        attachedFiles.restored.reduce(
                                          (sum, file) => sum + (file.size ?? 0),
                                          0,
                                        ),
                                      restoredCount:
                                        attachedFiles.restored.length,
                                      pendingPartIds:
                                        attachedFiles.pendingPartIds,
                                      restoreFiles: attachedFiles.restoreFiles,
                                      saved: attachedFiles.saved,
                                      unsavedPartIds:
                                        attachedFiles.unsavedPartIds,
                                      content: parts && (
                                        <parts.ConversationAttachmentChips
                                          reader={reader}
                                          files={attachedFiles}
                                          disabled={agentDisabled}
                                        />
                                      ),
                                    }
                                  : undefined
                              }
                              className={cn("bg-background/5 w-full")}
                              isWelcomeMode={isWelcomeMode}
                              threadId={threadId}
                              draftThreadId={isNewThread ? "new" : threadId}
                              status={
                                thread.isLoading
                                  ? "streaming"
                                  : thread.error
                                    ? "error"
                                    : "ready"
                              }
                              context={chatContext}
                              newPerson={
                                !isWelcomeMode || isRead
                                  ? isWelcomeMode && isNewPerson
                                  : null
                              }
                              newChatHeading={
                                isWelcomeMode ? t.newChat.heading : undefined
                              }
                              earlyComposer={!composerMounted}
                              extraHeader={
                                showScheduledTaskNotice ? (
                                  <ScheduledTaskNoticeSlot />
                                ) : undefined
                              }
                              offerStarterRows={
                                isWelcomeMode &&
                                !binding &&
                                !isMock &&
                                !isSkillMode
                              }
                              disabled={
                                isMock ||
                                env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY ===
                                  "true" ||
                                isUploading ||
                                firstConversationFull ||
                                agentDisabled ||
                                (stop.busy && !thread.isLoading) ||
                                conversationLoad === "loading"
                              }
                              chatChoice={chatChoice}
                              onContextChange={(context) =>
                                setSettings("context", context)
                              }
                              onGoalChange={setLocalGoal}
                              onSubmit={handleSubmit}
                              onStop={stop.stop}
                              allowBusySteer={!binding && canSteerInput}
                              onBusySubmit={
                                canSendInput ? sendInput : undefined
                              }
                            />
                            {welcomePeople === threadId &&
                              parts &&
                              instance &&
                              people.kind &&
                              people.people && (
                                <parts.ConversationPeople
                                  synth={instance}
                                  threadId={threadId}
                                  kind={people.kind}
                                  requesterId={people.requesterId}
                                  people={people.people}
                                  changed={() => void people.refresh()}
                                  removed={() =>
                                    router.replace("/workspace/chats/new")
                                  }
                                  close={() => setWelcomePeople(null)}
                                  returnFocus={welcomePeopleOpener}
                                  startAtAdd
                                />
                              )}
                            {binding && parts && instance && (
                              <parts.ConversationPrivacy
                                // Not the bare id: the paused notice beside it has that one.
                                key={`hearers:${threadId}`}
                                synth={instance}
                                kind={people.kind}
                                here={people.people}
                                readAgain={`${thread.isLoading}:${sharingChanges}`}
                              />
                            )}
                          </>
                        ) : (
                          <div
                            aria-hidden="true"
                            className={cn(
                              "bg-background/5 h-32 w-full rounded-2xl",
                            )}
                          />
                        )}
                        {env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true" && (
                          <div className="text-muted-foreground/67 w-full translate-y-12 text-center text-xs">
                            {t.common.notAvailableInDemoMode}
                          </div>
                        )}
                      </div>
                    </div>
                  </>
                )}
              </div>
            </div>
          </ChatBox>
        </SidecarProvider>
      </ThreadContext.Provider>
    </ConversationFilesContext.Provider>
  );
}
