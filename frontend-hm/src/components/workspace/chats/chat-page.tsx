"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { type PromptInputMessage } from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { ArtifactTrigger } from "@/components/workspace/artifacts";
import { BrowserTrigger } from "@/components/workspace/browser-view";
import { ContextUsageBadge } from "@/components/workspace/context-usage-badge";
import { ConversationExtensionActions } from "@/components/workspace/conversation-extension-actions";
import {
  canExportTranscript,
  ExportTrigger,
} from "@/components/workspace/export-trigger";
import { GoalStatus } from "@/components/workspace/goal-status";
import {
  InputBox,
  type InputBoxSubmitOptions,
} from "@/components/workspace/input-box";
import { AgentAvailabilityNotice } from "@/components/workspace/instances/agent-header";
import {
  MessageList,
  MESSAGE_LIST_DEFAULT_PADDING_BOTTOM,
} from "@/components/workspace/messages";
import { ThreadContext } from "@/components/workspace/messages/context";
import { usePersonName } from "@/components/workspace/person-name";
import { SharedHistoryBoundary } from "@/components/workspace/shared-conversations/history";
import { ShareConversationTrigger } from "@/components/workspace/shared-conversations/share-trigger";
import {
  SidecarProvider,
  SidecarTrigger,
} from "@/components/workspace/sidecar";
import { TelegramWelcomeCard } from "@/components/workspace/telegram/welcome-card";
import { ThreadBackgroundTasks } from "@/components/workspace/thread-background-tasks";
import { ThreadRunInputs } from "@/components/workspace/thread-run-inputs";
import { ThreadScheduledTasksLink } from "@/components/workspace/thread-scheduled-tasks-link";
import { ThreadSubagentBatches } from "@/components/workspace/thread-subagent-batches";
import { ThreadTitle } from "@/components/workspace/thread-title";
import { TodoList } from "@/components/workspace/todo-list";
import { TokenUsageIndicator } from "@/components/workspace/token-usage-indicator";
import { useActiveGoal } from "@/components/workspace/use-active-goal";
import { Welcome } from "@/components/workspace/welcome";
import { useConversationAttachments } from "@/core/agent-instances/conversation-attachments";
import {
  useConversationDetails,
  useConversationPeople,
} from "@/core/agent-instances/conversation-details";
import { additionsOf } from "@/core/agent-instances/conversation-notices";
import {
  conversationIdentity,
  conversationSendBlock,
  isSomeoneElses,
} from "@/core/agent-instances/conversation-presentation";
import {
  hasFinalAgentAnswer,
  useNewestAgentRun,
} from "@/core/agent-instances/newest-run";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import { filesFull, pausedNotice } from "@/core/agent-instances/refusals";
import { isOwner } from "@/core/agent-instances/synths";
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
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { isHiddenFromUIMessage } from "@/core/messages/utils";
import { useModels } from "@/core/models/hooks";
import { useNotification } from "@/core/notification/hooks";
import { useLocalSettings, useThreadSettings } from "@/core/settings";
import { subagentBatchesKey } from "@/core/subagent-batches";
import type { AgentTarget } from "@/core/telegram-bots/web-pages";
import {
  useBranchThread,
  useThreadMetadata,
  useThreadStream,
  useThreadTokenUsage,
} from "@/core/threads/hooks";
import {
  selectContextUsage,
  threadTokenUsageToTokenUsage,
} from "@/core/threads/token-usage";
import { textOfMessage } from "@/core/threads/utils";
import { env } from "@/env";
import { cn } from "@/lib/utils";

import { AgentWelcome } from "./agent-welcome";
import { branchRefusal } from "./branch-refusal";
import { ChatBox } from "./chat-box";
import { ConversationAgentHeader } from "./conversation-agent-header";
import { ConversationAttachmentChips } from "./conversation-attachment-chips";
import { ConversationFileDropHint } from "./conversation-file-drop-hint";
import { ConversationFilesContext } from "./conversation-files";
import { ConversationFilesPanel } from "./conversation-files-panel";
import { ConversationPeople } from "./conversation-people";
import { FilesStateNotice } from "./files-state-notice";
import { InstanceRunNotice } from "./instance-run-notice";
import { useSpecificChatMode } from "./use-chat-mode";
import { useConversationStop } from "./use-conversation-stop";
import { usePrewarmWorkspace } from "./use-prewarm-workspace";
import { useThreadChat } from "./use-thread-chat";

export default function ChatPage() {
  const { t } = useI18n();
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
  // A new thread's sandbox starts building the moment the page opens, so the
  // first turn does not pay the cold start while the person watches.
  usePrewarmWorkspace({ threadId, enabled: isNewThread && !isMock });
  // `isNewThread` tracks whether the backend has the thread yet — gates the
  // SDK's history fetch (see issue #2746).  `isWelcomeMode` is the visual
  // welcome layout (centered input, hero, quick actions); we flip it to false
  // the moment the user submits so the UI animates immediately, even though
  // `isNewThread` stays true until the backend actually creates the thread.
  const [isWelcomeMode, setIsWelcomeMode] = useState(isNewThread);
  const [settings, setSettings] = useThreadSettings(threadId);
  const [localSettings, setLocalSettings] = useLocalSettings();
  const { enabled: browserControlEnabled } = useBrowserControlEnabled();
  const storage = useStorage();
  const branding = useBranding();
  const { tokenUsageEnabled } = useModels();
  const threadTokenUsage = useThreadTokenUsage(
    isNewThread || isMock ? undefined : threadId,
    { enabled: !isMock },
  );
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
  const branchThread = useBranchThread();
  const backendTokenUsage = threadTokenUsageToTokenUsage(threadTokenUsage.data);
  const contextUsage = selectContextUsage(threadTokenUsage.data);
  const mountedRef = useRef(false);
  useSpecificChatMode();

  useEffect(() => {
    mountedRef.current = true;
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
    pendingUsageMessages,
    sentTurn,
    sendMessage,
    regenerateMessage,
    editAndRegenerateMessage,
    isUploading,
    isHistoryLoading,
    messageTimes,
    hasMoreHistory,
    loadMoreHistory,
    runRefusal,
    agentRunRefusal,
    refusedNetworkRequests,
    sendInput,
    runInputs,
    canSendInput,
    activeRunId,
    activeRunStartedAt,
  } = useThreadStream({
    threadId: isNewThread ? undefined : threadId,
    displayThreadId: threadId,
    agentInstanceId: binding?.id,
    context: settings.context,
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
    onAdmitted: (createdThreadId, runId) => {
      newestRunCallbacks.current?.admitted(createdThreadId, runId);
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
          const textContent = textOfMessage(lastMessage);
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
  });
  const instance = resident.detail;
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
  const ownerName = usePersonName(instance?.owner_id ?? "", true);
  const reader = {
    name: binding?.name ?? "",
    isOwner: instance !== null && isOwner(instance),
    owner: instance?.owner_id === null ? null : (ownerName ?? "…"),
  };
  const refusedFull =
    agentRunRefusal?.refusal.reason === "files-full"
      ? agentRunRefusal.sequence
      : null;
  // Room is made outside this box, so it opens again when the person returns.
  const [roomMade, setRoomMade] = useState<number | null>(null);
  useEffect(() => {
    if (refusedFull === null) return;
    const release = () => setRoomMade(refusedFull);
    const timer = setTimeout(release, 30_000);
    window.addEventListener("focus", release);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("focus", release);
    };
  }, [refusedFull]);
  const sendBlock = binding
    ? conversationSendBlock({
        binding,
        detail: instance,
        feature,
        detailStatus: resident.status,
        pendingLifecycle: resident.pending,
        kind: people.kind,
        left: people.left,
        filesFull: refusedFull !== null && roomMade !== refusedFull,
      })
    : legacyCapabilities
      ? null
      : "loading";
  const agentDisabled = !legacyCapabilities && sendBlock !== null;
  const attachedFiles = useConversationAttachments({
    instanceId: binding?.id ?? null,
    homeScope: instance?.home_id
      ? `${instance.home_id}:${instance.home_generation ?? instance.generation}`
      : undefined,
    threadId,
    enabled: !!binding && !agentDisabled,
    changed: () => {
      void resident.refresh();
    },
  });
  const withdrawn =
    !!binding && (resident.status === "not-found" || people.left);
  const fileSentence = withdrawn ? t.synths.conversation.unavailable : null;
  const fileLocked =
    !legacyCapabilities && (!binding || !instance || withdrawn);
  const availability = instance ? agentBlock(instance, feature) : null;
  const sendNotice =
    binding && sendBlock ? (
      sendBlock === "suspended" ? (
        pausedNotice(t, reader)
      ) : sendBlock === "changing" ? (
        t.agentInstances.pending(binding.name)
      ) : sendBlock === "withdrawn" ? (
        t.synths.conversation.unavailable
      ) : sendBlock === "assignment" ? (
        t.synths.conversation.assignment
      ) : sendBlock === "files-full" ? (
        filesFull(t, reader)
      ) : sendBlock === "model-off" ? (
        t.sidebar.synthsUnavailable
      ) : sendBlock === "loading" ? null : instance && availability ? (
        <AgentAvailabilityNotice instance={instance} block={availability} />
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

  useEffect(() => {
    if (
      !isNewThread &&
      !isMock &&
      threadMetadata.data === null &&
      !threadMetadata.isLoading &&
      !threadMetadata.isFetching &&
      !isHistoryLoading &&
      !hasMoreHistory &&
      !hasThreadMessages
    ) {
      router.replace("/workspace/chats/new");
    }
  }, [
    hasMoreHistory,
    hasThreadMessages,
    isHistoryLoading,
    isMock,
    isNewThread,
    router,
    threadMetadata.data,
    threadMetadata.isFetching,
    threadMetadata.isLoading,
  ]);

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
    (messageId: string, supersededMessageIds: string[]) =>
      regenerateMessage(threadId, messageId, supersededMessageIds),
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
  // While someone else's reply runs, nothing can be added to it from here.
  const lastSent = synthConversation
    ? [...thread.messages]
        .reverse()
        .find(
          (message) =>
            message.type === "human" && !isHiddenFromUIMessage(message),
        )
    : undefined;
  const runOfSomeoneElse =
    thread.isLoading && !!lastSent && isSomeoneElses(lastSent, user?.id);
  const notices = useMemo(
    () => additionsOf(people.people ?? []),
    [people.people],
  );
  const participantIds = useMemo(
    () => people.people?.map((person) => person.user_id),
    [people.people],
  );

  const tokenUsageInlineMode = tokenUsageEnabled
    ? localSettings.tokenUsage.inlineMode
    : "off";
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

  return (
    <ConversationFilesContext.Provider
      value={{
        locked: fileLocked,
        sentence: fileSentence,
        agent: binding,
        detail: instance,
        providerName: branding.providerName,
        supportURL: branding.supportURL,
        refusedNetworkRequests,
      }}
    >
      <ThreadContext.Provider value={{ thread, isMock }}>
        <SidecarProvider
          parentThreadId={threadId}
          context={settings.context}
          isMock={isMock}
          enabled={legacyCapabilities}
        >
          <ChatBox threadId={threadId} browserEnabled={browserEnabled}>
            <div className="relative flex size-full min-h-0 justify-between">
              {binding && (
                <ConversationFileDropHint
                  key={`${threadId}:${binding.id}`}
                  name={binding.name}
                  enabled={!agentDisabled && !isMock}
                />
              )}
              <header
                className={cn(
                  "absolute top-0 right-0 left-0 flex shrink-0 items-center gap-2 px-2 sm:px-4",
                  binding ? "h-16" : "h-12",
                  isWelcomeMode
                    ? "bg-background/0 z-40 backdrop-blur-none"
                    : "bg-background/80 z-30 shadow-xs backdrop-blur",
                )}
              >
                {!isMock && <SidebarTrigger className="md:hidden" />}
                <div className="flex min-w-0 flex-1 items-center text-sm font-medium">
                  {binding ? (
                    <ConversationAgentHeader
                      binding={binding}
                      showConnections={!isMock && feature.connections === true}
                      detail={instance}
                      people={
                        instance &&
                        people.people &&
                        people.kind && (
                          <ConversationPeople
                            key={threadId}
                            synth={instance}
                            threadId={threadId}
                            kind={people.kind}
                            requesterId={people.requesterId}
                            people={people.people}
                            changed={() => void people.refresh()}
                            removed={() =>
                              router.replace("/workspace/chats/new")
                            }
                          />
                        )
                      }
                      alsoWorking={
                        !!instance &&
                        (thread.isLoading
                          ? people.kind !== "assignment" &&
                            instance.activity.assignments.length > 0
                          : instance.working)
                      }
                      title={
                        <ThreadTitle
                          threadId={threadId}
                          thread={thread}
                          canonicalTitle={threadMetadata.data?.values?.title}
                        />
                      }
                    />
                  ) : (
                    <ThreadTitle
                      threadId={threadId}
                      thread={thread}
                      canonicalTitle={threadMetadata.data?.values?.title}
                    />
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {!isNewThread &&
                    !isMock &&
                    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" && (
                      <ThreadBackgroundTasks threadId={threadId} />
                    )}
                  {!isNewThread &&
                    !isMock &&
                    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" && (
                      <ThreadSubagentBatches
                        threadId={threadId}
                        accountId={user?.id}
                        noticeContainer={batchNoticeContainer}
                        hideWhenEmpty={
                          !!binding && binding.requester_id !== user?.id
                        }
                      />
                    )}
                  {!isNewThread && !isMock && legacyCapabilities && (
                    <ThreadScheduledTasksLink threadId={threadId} />
                  )}
                  {tokenUsageEnabled ? (
                    <TokenUsageIndicator
                      threadId={isNewThread ? undefined : threadId}
                      backendUsage={backendTokenUsage}
                      contextUsage={contextUsage}
                      enabled={tokenUsageEnabled}
                      messages={thread.messages}
                      pendingMessages={pendingUsageMessages}
                      preferences={localSettings.tokenUsage}
                      onPreferencesChange={(preferences) =>
                        setLocalSettings("tokenUsage", preferences)
                      }
                    />
                  ) : (
                    <ContextUsageBadge contextUsage={contextUsage} />
                  )}
                  {legacyCapabilities && <SidecarTrigger />}
                  {synthConversation &&
                    instance &&
                    !withdrawn &&
                    people.kind !== "assignment" && (
                      <ConversationFilesPanel
                        synth={instance}
                        threadId={threadId}
                        reader={reader}
                        changed={() => setRoomMade(refusedFull)}
                      />
                    )}
                  {browserEnabled && <BrowserTrigger />}
                  {!isNewThread &&
                    !isMock &&
                    user &&
                    threadMetadata.isSuccess &&
                    !threadMetadata.isError &&
                    threadMetadata.data?.agent_instance === null &&
                    threadMetadata.data.owner_user_id === user.id &&
                    hasCeiling(user.permissions, "threads:write") && (
                      <ShareConversationTrigger
                        canExport={canExportTranscript(thread.messages.length)}
                        thread={threadId}
                        company={branding.companyName}
                      />
                    )}
                  <ExportTrigger threadId={threadId} />
                  {!isMock && threadMetadata.data && (
                    <ConversationExtensionActions
                      context={{
                        thread: threadMetadata.data,
                        messages: thread.messages,
                      }}
                    />
                  )}
                  {legacyCapabilities && <ArtifactTrigger />}
                </div>
              </header>
              <main className="flex min-h-0 max-w-full grow flex-col">
                <div className="flex min-h-0 flex-1 justify-center">
                  {binding && !hasThreadMessages && !isHistoryLoading ? (
                    <AgentWelcome
                      key={`${user?.id}:${threadId}:${binding.id}`}
                      binding={binding}
                      detail={instance}
                      threadId={threadId}
                    />
                  ) : (
                    <SharedHistoryBoundary
                      thread={threadId}
                      messages={thread.messages}
                      agent={binding}
                    >
                      <MessageList
                        sentTurn={sentTurn}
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
                          (isNewThread || isMock || threadMetadata.data != null)
                        }
                        className={cn(
                          "size-full",
                          !isWelcomeMode && (binding ? "pt-16" : "pt-10"),
                        )}
                        testId="main-message-list"
                        threadId={threadId}
                        thread={thread}
                        enableConversationOutline
                        paddingBottom={MESSAGE_LIST_DEFAULT_PADDING_BOTTOM}
                        hasMoreHistory={hasMoreHistory}
                        loadMoreHistory={loadMoreHistory}
                        isHistoryLoading={isHistoryLoading}
                        tokenUsageInlineMode={tokenUsageInlineMode}
                        canRegenerate={
                          !isNewThread &&
                          !isMock &&
                          env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" &&
                          !isUploading &&
                          !thread.isLoading
                        }
                        onRegenerateMessage={handleRegenerate}
                        canEdit={
                          !isNewThread &&
                          !isMock &&
                          env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" &&
                          !isUploading &&
                          !thread.isLoading &&
                          !branchThread.isPending &&
                          !hasGoal &&
                          !hasOpenHumanInputCard
                        }
                        onEditAndRegenerateMessage={handleEditAndRegenerate}
                        onSubmitHumanInput={
                          isMock ||
                          agentDisabled ||
                          env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                            ? undefined
                            : handleSubmitHumanInput
                        }
                        synthReader={
                          synthConversation ? (user?.id ?? "") : undefined
                        }
                        notices={notices}
                        messageTimes={messageTimes}
                        canBranch={
                          (!binding ||
                            (people.kind === "conversation" &&
                              sendBlock === null)) &&
                          !isNewThread &&
                          !isMock &&
                          env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" &&
                          !isUploading &&
                          !thread.isLoading &&
                          !branchThread.isPending
                        }
                        onBranchTurn={
                          !binding ||
                          (people.kind === "conversation" && sendBlock === null)
                            ? handleBranchTurn
                            : undefined
                        }
                      />
                    </SharedHistoryBoundary>
                  )}
                </div>
                <div
                  className={cn(
                    "right-0 bottom-0 left-0 z-30 flex justify-center px-3 sm:px-4",
                    isWelcomeMode ? "absolute" : "relative shrink-0 pb-4",
                  )}
                >
                  <div
                    className={cn(
                      "relative w-full",
                      isWelcomeMode &&
                        "-translate-y-[calc(50vh-48px)] sm:-translate-y-[calc(50vh-96px)]",
                      isWelcomeMode
                        ? "max-w-(--container-width-sm)"
                        : "max-w-(--container-width-md)",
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
                    {mountedRef.current ? (
                      <>
                        {threadMetadata.isError &&
                          !legacyCapabilities &&
                          !binding && (
                            <div
                              role="alert"
                              className="flex items-center gap-2"
                            >
                              {t.chat.conversationLoadFailed}
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                onClick={() => window.location.reload()}
                              >
                                {t.chat.reloadConversation}
                              </Button>
                            </div>
                          )}
                        {binding && <div ref={setBatchNoticeContainer} />}
                        {sendNotice && <div role="alert">{sendNotice}</div>}
                        {stop.message && <div role="alert">{stop.message}</div>}
                        {binding &&
                          agentRunRefusal &&
                          sendBlock !== "files-full" && (
                            <InstanceRunNotice
                              binding={binding}
                              detail={instance}
                              refusal={agentRunRefusal.refusal}
                            />
                          )}
                        {binding &&
                          !agentRunRefusal &&
                          newestRun.notice &&
                          (newestRun.notice.kind === "service" ? (
                            <p role="alert">
                              {t.agentInstances.interruptedByService}
                            </p>
                          ) : (
                            <InstanceRunNotice
                              binding={binding}
                              detail={instance}
                              refusal={newestRun.notice.refusal}
                            />
                          ))}
                        {fileNotice && (
                          <FilesStateNotice refusal={fileNotice} area="chat" />
                        )}
                        {!runOfSomeoneElse && (
                          <ThreadRunInputs
                            account={user?.id}
                            inputs={runInputs}
                            threadId={
                              isNewThread || isMock ? undefined : threadId
                            }
                            isRunning={thread.isLoading}
                          />
                        )}
                        <InputBox
                          allowStop={stop.allowed}
                          stopDisabled={stop.busy}
                          allowAttachments={legacyCapabilities || !!binding}
                          conversationFilePicker={
                            legacyCapabilities ||
                            (!!binding && !!instance && !agentDisabled)
                          }
                          attachmentsUnavailable={filesUnavailable}
                          storageRefusal={runRefusal}
                          agentRefusal={agentRunRefusal}
                          agentFiles={
                            binding
                              ? {
                                  name: binding.name,
                                  id: binding.id,
                                  private: instance?.sharing === "private",
                                  people: participantIds,
                                  homeScope: JSON.stringify([
                                    instance?.home_id,
                                    instance?.home_generation ??
                                      instance?.generation,
                                    instance?.access,
                                  ]),
                                  uploading: attachedFiles.uploading,
                                  restoredCount: attachedFiles.restored.length,
                                  restoreFiles: attachedFiles.restoreFiles,
                                  content: (
                                    <ConversationAttachmentChips
                                      reader={reader}
                                      files={attachedFiles}
                                      disabled={agentDisabled}
                                    />
                                  ),
                                }
                              : undefined
                          }
                          className={cn(
                            "bg-background/5 w-full",
                            isWelcomeMode && "-translate-y-2 sm:-translate-y-4",
                          )}
                          isWelcomeMode={isWelcomeMode}
                          threadId={threadId}
                          draftThreadId={isNewThread ? "new" : threadId}
                          autoFocus={isWelcomeMode}
                          status={
                            thread.isLoading
                              ? "streaming"
                              : thread.error
                                ? "error"
                                : "ready"
                          }
                          context={settings.context}
                          extraHeader={
                            isWelcomeMode &&
                            !hasGoal &&
                            !hasTodos && <Welcome />
                          }
                          extraFooter={
                            isWelcomeMode &&
                            !hasGoal &&
                            !hasTodos && <TelegramWelcomeCard />
                          }
                          disabled={
                            isMock ||
                            env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true" ||
                            isUploading ||
                            firstConversationFull ||
                            agentDisabled ||
                            (stop.busy && !thread.isLoading) ||
                            (!isNewThread && isHistoryLoading)
                          }
                          onContextChange={(context) =>
                            setSettings("context", context)
                          }
                          onGoalChange={setLocalGoal}
                          onSubmit={handleSubmit}
                          onStop={stop.stop}
                          onBusySubmit={
                            canSendInput && !runOfSomeoneElse
                              ? sendInput
                              : undefined
                          }
                        />
                        {binding &&
                          instance &&
                          people.kind !== "assignment" && (
                            <p className="text-muted-foreground mt-2 text-center text-xs">
                              {instance.sharing === "private"
                                ? t.synths.privateNotice(binding.name)
                                : t.synths.conversation.privacy(binding.name)}
                            </p>
                          )}
                      </>
                    ) : (
                      <div
                        aria-hidden="true"
                        className={cn(
                          "bg-background/5 h-32 w-full rounded-2xl",
                          isWelcomeMode && "-translate-y-2 sm:-translate-y-4",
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
              </main>
            </div>
          </ChatBox>
        </SidecarProvider>
      </ThreadContext.Provider>
    </ConversationFilesContext.Provider>
  );
}
