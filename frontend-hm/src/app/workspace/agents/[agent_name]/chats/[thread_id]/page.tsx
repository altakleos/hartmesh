"use client";

import { notFound, useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import type { PromptInputMessage } from "@/components/ai-elements/prompt-input";
import { AgentWelcome } from "@/components/workspace/agent-welcome";
import {
  ChatBox,
  usePrewarmWorkspace,
  useThreadChat,
} from "@/components/workspace/chats";
import { ConversationHeader } from "@/components/workspace/chats/conversation-header";
import {
  ConversationLoadNotice,
  useConversationLoad,
} from "@/components/workspace/chats/conversation-load";
import { GoalStatus } from "@/components/workspace/goal-status";
import {
  InputBox,
  type InputBoxSubmitOptions,
} from "@/components/workspace/input-box";
import {
  MessageList,
  MESSAGE_LIST_DEFAULT_PADDING_BOTTOM,
} from "@/components/workspace/messages";
import { ThreadContext } from "@/components/workspace/messages/context";
import { SidecarProvider } from "@/components/workspace/sidecar";
import { ThreadRunInputs } from "@/components/workspace/thread-run-inputs";
import { TodoList } from "@/components/workspace/todo-list";
import { useActiveGoal } from "@/components/workspace/use-active-goal";
import { useAgent } from "@/core/agents";
import { useConversationSharing } from "@/core/artifacts/conversation-sharing";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBrowserControlEnabled, useRunInputsEnabled } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import {
  buildHumanInputResponseText,
  hasOpenHumanInputRequest,
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { readerTextOfMessage } from "@/core/messages/model-failure";
import { isHiddenFromUIMessage } from "@/core/messages/utils";
import { useTokenCounts } from "@/core/models/token-counts";
import { useChatChoice } from "@/core/models/use-chat-choice";
import { useNotification } from "@/core/notification/hooks";
import { useThreadSettings } from "@/core/settings";
import { useThreadMetadata, useThreadStream } from "@/core/threads/hooks";
import { pathOfThread } from "@/core/threads/utils";
import { env } from "@/env";
import { cn } from "@/lib/utils";

export default function AgentChatPage() {
  const { t } = useI18n();

  const { agent_name } = useParams<{
    agent_name: string;
  }>();

  const {
    agent,
    isLoading: isAgentLoading,
    error: agentError,
  } = useAgent(agent_name);

  const { user } = useAuth();
  const runInputsEnabled = useRunInputsEnabled(!!user);
  const { threadId, setThreadId, isNewThread, setIsNewThread, isMock } =
    useThreadChat();
  useConversationSharing(threadId, !isNewThread && !isMock);
  // A new thread's sandbox starts building the moment the page opens, so the
  // first turn does not pay the cold start while the person watches.
  usePrewarmWorkspace({ threadId, enabled: isNewThread && !isMock });
  // `isNewThread` gates history/token-usage fetches until the backend creates
  // the thread. `isWelcomeMode` controls only the centered welcome layout, so
  // it can flip immediately on submit without triggering eager history loads.
  const [isWelcomeMode, setIsWelcomeMode] = useState(isNewThread);
  const [settings, setSettings] = useThreadSettings(threadId);
  const chatChoice = useChatChoice(threadId, {
    isNew: isNewThread,
    agentModel: agent?.model,
    isLoading: isAgentLoading,
    isUnread: !agent && !!agentError,
    isOff: isMock,
  });
  const chatContext = useMemo(
    () => ({ ...settings.context, ...chatChoice?.context }),
    [settings.context, chatChoice?.context],
  );
  const { enabled: browserControlEnabled } = useBrowserControlEnabled();
  const tokenUsageInlineMode = useTokenCounts();
  const threadMetadata = useThreadMetadata(threadId, {
    enabled: !isNewThread && !isMock,
    isMock,
  });

  const { showNotification } = useNotification();

  useEffect(() => {
    setIsWelcomeMode(isNewThread);
  }, [isNewThread]);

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
    hasMoreHistory,
    loadMoreHistory,
    sendInput,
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
    context: { ...chatContext, agent_name: agent_name },
    isMock,
    runInputs: runInputsEnabled && user?.id ? { account: user.id } : null,
    onSend: () => {
      setIsWelcomeMode(false);
    },
    onAdmitted: (createdThreadId, _runId, choice) =>
      chatChoice?.admitted(createdThreadId, choice),
    onStart: (createdThreadId) => {
      // ! Important: Never use next.js router for navigation in this case, otherwise it will cause the thread to re-mount and lose all states. Use native history API instead.
      history.replaceState(
        null,
        "",
        `/workspace/agents/${agent_name}/chats/${createdThreadId}`,
      );
      setThreadId(createdThreadId);
      setIsNewThread(false);
    },
    onFinish: (state) => {
      if (document.hidden || !document.hasFocus()) {
        let body = "Conversation finished";
        const lastMessage = state.messages[state.messages.length - 1];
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
      const sendPromise = sendMessage(
        threadId,
        message,
        { agent_name },
        { ...options, keepSentMessageInView: true },
      );
      if (
        message.files.length > 0 ||
        options?.savedFiles?.length ||
        options?.conversationReferences?.length
      ) {
        return sendPromise;
      }
      void sendPromise;
    },
    [sendMessage, threadId, agent_name],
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
        { agent_name },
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
    [agent_name, sendMessage, threadId],
  );

  const handleStop = useCallback(async () => {
    await thread.stop();
  }, [thread]);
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

  const hasTodos = (thread.values.todos?.length ?? 0) > 0;
  const agentBrowserEnabled =
    agent !== null &&
    (agent.tool_groups == null || agent.tool_groups.includes("browser"));
  const browserEnabled =
    !isNewThread && !isMock && browserControlEnabled && agentBrowserEnabled;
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
    !thread.messages.length &&
    !isHistoryLoading
  )
    notFound();

  return (
    <ThreadContext.Provider value={{ thread, isMock }}>
      <SidecarProvider
        parentThreadId={threadId}
        context={{ ...chatContext, agent_name }}
        chatChoice={chatChoice}
        isMock={isMock}
      >
        <ChatBox threadId={threadId} browserEnabled={browserEnabled}>
          <div className="relative flex size-full min-h-0 flex-col">
            <ConversationHeader
              key={threadId}
              threadId={threadId}
              metadata={threadMetadata.data}
              isNew={isNewThread}
              legacyCapabilities
              browserEnabled={browserEnabled}
              customAgent={agent?.name ?? agent_name}
              newHref={pathOfThread("new", { agent_name })}
            />
            <div className="flex min-h-0 max-w-full grow flex-col">
              {conversationLoad === "failed" ? (
                <ConversationLoadNotice />
              ) : (
                <>
                  <div className="flex min-h-0 flex-1 justify-center">
                    <MessageList
                      sentTurn={sentTurn}
                      activeRunId={activeRunId}
                      activeRunStartedAt={activeRunStartedAt}
                      agentTarget={{ kind: "custom_agent", name: agent_name }}
                      archiveDownloadsEnabled={
                        isNewThread || isMock || threadMetadata.data != null
                      }
                      className="size-full"
                      testId="main-message-list"
                      threadId={threadId}
                      thread={thread}
                      enableConversationOutline
                      replyIssues={replyIssues}
                      stoppedBeforeReply={stoppedBeforeReply}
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
                      onResendMessage={
                        !isNewThread &&
                        !isMock &&
                        env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true"
                          ? resendMessage
                          : undefined
                      }
                      canEdit={
                        !isNewThread &&
                        !isMock &&
                        env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" &&
                        !isUploading &&
                        !thread.isLoading &&
                        !hasGoal &&
                        !hasOpenHumanInputCard
                      }
                      onEditAndRegenerateMessage={handleEditAndRegenerate}
                      onSubmitHumanInput={
                        isMock || env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"
                          ? undefined
                          : handleSubmitHumanInput
                      }
                    />
                  </div>

                  <div
                    className={cn(
                      "right-0 bottom-0 left-0 z-30 flex justify-center px-3 sm:px-4",
                      "relative shrink-0 pb-4",
                    )}
                  >
                    <div className="relative w-full max-w-[720px]">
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

                      <ThreadRunInputs
                        account={user?.id}
                        inputs={runInputs}
                        messages={thread.messages}
                        threadId={isNewThread || isMock ? undefined : threadId}
                        isRunning={thread.isLoading}
                      />
                      <InputBox
                        replyIssues={replyIssues}
                        sendFailure={composerSendFailure}
                        clearSendFailure={clearComposerSendFailure}
                        newChatHref={pathOfThread("new", { agent_name })}
                        allowTranscription={
                          isNewThread ||
                          threadMetadata.data?.agent_instance === null
                        }
                        conversationFilePicker
                        className={cn("bg-background/5 w-full")}
                        isWelcomeMode={isWelcomeMode}
                        threadId={threadId}
                        draftThreadId={isNewThread ? "new" : threadId}
                        draftAgentName={agent_name}
                        agentReasoning={
                          isNewThread ||
                          threadMetadata.data?.agent_instance === null
                            ? agent
                            : undefined
                        }
                        defaultModelName={agent?.model}
                        defaultModelLoading={isAgentLoading}
                        status={
                          thread.error
                            ? "error"
                            : thread.isLoading
                              ? "streaming"
                              : "ready"
                        }
                        context={chatContext}
                        extraHeader={
                          isWelcomeMode &&
                          !hasGoal &&
                          !hasTodos && (
                            <AgentWelcome
                              agent={agent}
                              agentName={agent_name}
                            />
                          )
                        }
                        disabled={
                          env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true" ||
                          isUploading ||
                          conversationLoad === "loading"
                        }
                        chatChoice={chatChoice}
                        onContextChange={(context) =>
                          setSettings("context", context)
                        }
                        onGoalChange={setLocalGoal}
                        onSubmit={handleSubmit}
                        onStop={handleStop}
                        allowBusySteer={canSteerInput}
                        onBusySubmit={canSendInput ? sendInput : undefined}
                      />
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
  );
}
