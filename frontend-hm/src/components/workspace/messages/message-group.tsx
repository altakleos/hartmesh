import type { Message } from "@langchain/langgraph-sdk";
import {
  BookOpenTextIcon,
  TriangleAlertIcon,
  ChevronUp,
  CoinsIcon,
  FolderOpenIcon,
  GlobeIcon,
  LightbulbIcon,
  ListTodoIcon,
  MessageCircleQuestionMarkIcon,
  MessageSquareTextIcon,
  MonitorIcon,
  NotebookPenIcon,
  SearchIcon,
  SquareTerminalIcon,
  WrenchIcon,
  ExternalLinkIcon,
} from "lucide-react";
import { memo, useEffect, useMemo, useState } from "react";

import {
  ChainOfThought,
  ChainOfThoughtContent,
  ChainOfThoughtSearchResult,
  ChainOfThoughtSearchResults,
  ChainOfThoughtStep,
} from "@/components/ai-elements/chain-of-thought";
import { CodeBlock } from "@/components/ai-elements/code-block";
import { Button } from "@/components/ui/button";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import {
  buildWriteFileArtifactURL,
  resolveArtifactURL,
} from "@/core/artifacts/utils";
import { normalizeCitationUrl } from "@/core/citations/sources";
import {
  connectionCards,
  fill,
  suggestedServices,
} from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";
import { getMessageRunId } from "@/core/messages/run-duration";
import {
  getToolCalls,
  hasUnclearResult,
  isDecodedToolCall,
  repeatedToolCallIds,
} from "@/core/messages/tool-calls";
import { isErrorToolMessage } from "@/core/messages/tool-error";
import { toolStepHeading } from "@/core/messages/tool-step";
import { formatTokenCount } from "@/core/messages/usage";
import type { TokenDebugStep } from "@/core/messages/usage-model";
import {
  extractContentFromMessage,
  extractReasoningContentFromMessage,
  extractTextFromMessage,
} from "@/core/messages/utils";
import { stringArg } from "@/core/tools/utils";
import { extractTitleFromMarkdown } from "@/core/utils/markdown";
import { env } from "@/env";
import { cn, externalLinkClass } from "@/lib/utils";

import { useArtifacts } from "../artifacts";
import { useMaybeBrowserView } from "../browser-view";
import { ReconnectCards } from "../connections/reconnect-cards";
import { ServiceBlockCards } from "../connections/service-notices";
import { SuggestedConnection } from "../connections/suggested-connection";
import { FlipDisplay } from "../flip-display";
import { Tooltip } from "../tooltip";

import { ConnectionUse } from "./connection-use";
import { MarkdownContent } from "./markdown-content";
import { NetworkDenials } from "./network-denials";

interface MessageGroupProps {
  className?: string;
  replySteps?: boolean;
  messages: Message[];
  isLoading?: boolean;
  deferBrowserPreviews?: boolean;
  tokenDebugSteps?: TokenDebugStep[];
  showTokenDebugSummaries?: boolean;
  threadId?: string;
}

const MAX_SEARCH_RESULT_SUMMARY_LENGTH = 1_000;
function normalizeSearchResultSummary(value: unknown) {
  if (typeof value !== "string") {
    return null;
  }
  const summary = value.trim();
  return summary === "" ? null : summary;
}

function truncateSearchResultSummary(summary: string) {
  if (summary.length <= MAX_SEARCH_RESULT_SUMMARY_LENGTH) {
    return summary;
  }

  let end = MAX_SEARCH_RESULT_SUMMARY_LENGTH - 1;
  const lastCodeUnit = summary.charCodeAt(end - 1);
  const nextCodeUnit = summary.charCodeAt(end);
  if (
    lastCodeUnit >= 0xd800 &&
    lastCodeUnit <= 0xdbff &&
    nextCodeUnit >= 0xdc00 &&
    nextCodeUnit <= 0xdfff
  ) {
    end -= 1;
  }
  return `${summary.slice(0, end)}…`;
}

function MessageGroupComponent({
  className,
  messages,
  isLoading = false,
  deferBrowserPreviews = false,
  replySteps = false,
  tokenDebugSteps = [],
  showTokenDebugSummaries = false,
  threadId,
}: MessageGroupProps) {
  const { t } = useI18n();
  const [showAbove, setShowAbove] = useState(
    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true",
  );
  const [showLastThinking, setShowLastThinking] = useState(
    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true",
  );
  const cards = useMemo(() => connectionCards(messages), [messages]);
  const suggestions = useMemo(() => suggestedServices(messages), [messages]);
  const toolData = useMemo(() => indexToolCallData(messages), [messages]);
  const steps = useMemo(
    () => convertToSteps(messages, toolData),
    [messages, toolData],
  );
  const conversation = useConversationFiles();
  const stepIndexByStep = useMemo(
    () => new Map(steps.map((step, index) => [step, index] as const)),
    [steps],
  );
  const debugStepByMessageId = useMemo(
    () =>
      new Map(
        tokenDebugSteps.map(
          (step) => [step.messageId || step.id, step] as const,
        ),
      ),
    [tokenDebugSteps],
  );
  const toolCallCountByMessageId = useMemo(() => {
    const counts = new Map<string, number>();

    for (const step of steps) {
      if (step.type !== "toolCall" || !step.messageId) {
        continue;
      }

      counts.set(step.messageId, (counts.get(step.messageId) ?? 0) + 1);
    }

    return counts;
  }, [steps]);
  const lastToolCallStep = useMemo(() => {
    const filteredSteps = steps.filter((step) => step.type === "toolCall");
    return filteredSteps[filteredSteps.length - 1];
  }, [steps]);
  const aboveLastToolCallSteps = useMemo(() => {
    if (lastToolCallStep) {
      const index = stepIndexByStep.get(lastToolCallStep) ?? -1;
      return steps.slice(0, index);
    }
    return [];
  }, [lastToolCallStep, stepIndexByStep, steps]);
  const afterLastToolCallAssistantTextSteps = useMemo(() => {
    if (!lastToolCallStep) {
      return [];
    }
    const index = stepIndexByStep.get(lastToolCallStep) ?? -1;
    return steps
      .slice(index + 1)
      .filter((step) => step.type === "assistantText");
  }, [lastToolCallStep, stepIndexByStep, steps]);
  const collapsibleAboveLastToolCallSteps = useMemo(
    () =>
      aboveLastToolCallSteps.filter((step) => step.type !== "assistantText"),
    [aboveLastToolCallSteps],
  );
  const lastReasoningStep = useMemo(() => {
    if (lastToolCallStep) {
      const index = stepIndexByStep.get(lastToolCallStep) ?? -1;
      return steps.slice(index + 1).find((step) => step.type === "reasoning");
    } else {
      const filteredSteps = steps.filter((step) => step.type === "reasoning");
      return filteredSteps[filteredSteps.length - 1];
    }
  }, [lastToolCallStep, stepIndexByStep, steps]);
  // Assistant text emitted after the trailing reasoning is the answer that
  // reasoning produced, so it renders below the reasoning disclosure. The
  // settled assistant bubble always paints reasoning above content, and the
  // streaming processing group has to agree or the two swap places the moment
  // the turn ends (#4576). Text emitted before that reasoning keeps its
  // earlier position.
  const belowLastReasoningAssistantTextSteps = useMemo(() => {
    if (!lastReasoningStep) {
      return [];
    }
    const index = stepIndexByStep.get(lastReasoningStep) ?? -1;
    return steps
      .slice(index + 1)
      .filter((step) => step.type === "assistantText");
  }, [lastReasoningStep, stepIndexByStep, steps]);
  const belowLastReasoningSteps = useMemo(
    () => new Set<CoTStep>(belowLastReasoningAssistantTextSteps),
    [belowLastReasoningAssistantTextSteps],
  );
  const firstEligibleDebugSummaryStepIndexByMessageId = useMemo(() => {
    const firstIndices = new Map<string, number>();

    if (!showTokenDebugSummaries) {
      return firstIndices;
    }

    for (const [index, step] of steps.entries()) {
      const messageId = step.messageId;
      if (!messageId || firstIndices.has(messageId)) {
        continue;
      }

      const debugStep = debugStepByMessageId.get(messageId);
      if (!debugStep) {
        continue;
      }

      const toolCallCount = toolCallCountByMessageId.get(messageId) ?? 0;
      if (!debugStep.sharedAttribution && toolCallCount > 0) {
        continue;
      }
      if (
        !debugStep.sharedAttribution &&
        toolCallCount === 0 &&
        debugStep.label === t.common.thinking &&
        debugStep.secondaryLabels.length === 0
      ) {
        continue;
      }

      firstIndices.set(messageId, index);
    }

    return firstIndices;
  }, [
    debugStepByMessageId,
    showTokenDebugSummaries,
    steps,
    t.common.thinking,
    toolCallCountByMessageId,
  ]);

  const renderDebugSummary = (
    messageId: string | undefined,
    stepIndex: number,
  ) => {
    if (!showTokenDebugSummaries || !messageId) {
      return null;
    }

    const debugStep = debugStepByMessageId.get(messageId);
    if (!debugStep) {
      return null;
    }
    if (
      firstEligibleDebugSummaryStepIndexByMessageId.get(messageId) !== stepIndex
    ) {
      return null;
    }

    return (
      <ChainOfThoughtStep
        key={`token-debug-${messageId}`}
        icon={CoinsIcon}
        label={
          <DebugStepLabel
            label={debugStep.label}
            token={formatDebugToken(debugStep, t)}
          />
        }
        description={
          debugStep.sharedAttribution
            ? t.tokenUsage.sharedAttribution
            : undefined
        }
      >
        {debugStep.secondaryLabels.length > 0 && (
          <ChainOfThoughtSearchResults>
            {debugStep.secondaryLabels.map((label, index) => (
              <ChainOfThoughtSearchResult
                key={`${debugStep.id}-${index}-${label}`}
              >
                {label}
              </ChainOfThoughtSearchResult>
            ))}
          </ChainOfThoughtSearchResults>
        )}
      </ChainOfThoughtStep>
    );
  };

  const renderToolCall = (
    step: CoTToolCallStep,
    options?: { isLast?: boolean },
  ) => {
    const debugStep =
      showTokenDebugSummaries && step.messageId
        ? debugStepByMessageId.get(step.messageId)
        : undefined;

    return (
      <ToolCall
        key={step.id}
        {...step}
        suggestedName={
          step.id ? suggestions.get(step.id)?.serviceName : undefined
        }
        threadId={threadId}
        isLast={options?.isLast}
        isLoading={isLoading}
        deferBrowserPreview={deferBrowserPreviews}
        tokenDebugStep={
          debugStep && !debugStep.sharedAttribution ? debugStep : undefined
        }
      />
    );
  };

  const renderAssistantText = (step: CoTAssistantTextStep) =>
    replySteps ? (
      <MarkdownContent
        className="theme-answer"
        key={step.id}
        content={step.content}
        isLoading={isLoading}
        replyTables
      />
    ) : (
      <ChainOfThoughtStep
        key={step.id}
        icon={MessageSquareTextIcon}
        label={
          <MarkdownContent
            content={step.content}
            isLoading={isLoading}
            replyTables={replySteps}
          />
        }
      ></ChainOfThoughtStep>
    );

  const renderStep = (step: CoTStep) => {
    const stepIndex = stepIndexByStep.get(step) ?? -1;
    if (step.type === "assistantText") {
      return [
        renderDebugSummary(step.messageId, stepIndex),
        renderAssistantText(step),
      ];
    }
    if (step.type === "reasoning") {
      return [
        renderDebugSummary(step.messageId, stepIndex),
        <ChainOfThoughtStep
          key={step.id}
          label={
            <MarkdownContent
              content={step.reasoning ?? ""}
              isLoading={isLoading}
            />
          }
        ></ChainOfThoughtStep>,
      ];
    }

    return [
      renderDebugSummary(step.messageId, stepIndex),
      renderToolCall(step),
    ];
  };

  const toolSteps = replySteps
    ? steps.filter((step) => step.type === "toolCall")
    : [];
  const readCount = toolSteps.filter(
    (step) => step.name === "read_file" && !step.unconfirmed,
  ).length;
  const createdCount = toolSteps.filter(
    (step) => step.name === "write_file" && !step.unconfirmed,
  ).length;
  const copy = t.reply;
  const stepSummary =
    readCount + createdCount !== toolSteps.length
      ? copy.stepCount(toolSteps.length)
      : readCount && createdCount
        ? copy.filesReadAndCreated(readCount, createdCount)
        : readCount
          ? copy.filesRead(readCount)
          : copy.filesCreated(createdCount);
  const lastReasoningDebugStep =
    showTokenDebugSummaries && lastReasoningStep?.messageId
      ? debugStepByMessageId.get(lastReasoningStep.messageId)
      : undefined;

  return (
    <ChainOfThought
      className={cn(
        "w-full gap-2",
        !replySteps && "rounded-lg border p-0.5",
        className,
      )}
      open={true}
    >
      {replySteps && toolSteps.length > 0 && (
        <>
          <Button
            type="button"
            variant="ghost"
            aria-expanded={showAbove}
            className="text-muted-foreground h-auto min-h-11 max-w-full justify-start gap-1.5 px-1 text-left text-xs whitespace-normal has-[>svg]:px-1"
            onClick={() => setShowAbove((shown) => !shown)}
          >
            <ChevronUp
              className={cn("size-4", showAbove ? "" : "rotate-180")}
            />
            <span>{`${stepSummary} · ${showAbove ? copy.hideSteps : copy.showSteps}`}</span>
          </Button>
          <ul hidden={!showAbove} className="space-y-1 pb-2 pl-4">
            {toolSteps.map((step, index) => (
              <li key={step.id ?? index}>
                <details>
                  <summary className="hover:bg-muted focus-visible:ring-ring min-h-11 cursor-pointer rounded-md px-2 py-3 text-sm focus-visible:ring-2">
                    {step.failed ? (
                      <span className="inline-flex min-w-0 items-start gap-2">
                        <TriangleAlertIcon
                          className="text-warn mt-0.5 size-4 shrink-0"
                          aria-hidden="true"
                        />
                        <span className="wrap-anywhere">
                          {copy.stepDidNotFinish(
                            toolStepHeading(step, t.toolCalls),
                          )}
                        </span>
                      </span>
                    ) : (
                      toolStepHeading(step, t.toolCalls)
                    )}
                  </summary>
                  <div className="pl-4">
                    {renderToolCall(step, {
                      isLast: step === lastToolCallStep,
                    })}
                  </div>
                </details>
              </li>
            ))}
          </ul>
        </>
      )}
      {!replySteps && collapsibleAboveLastToolCallSteps.length > 0 && (
        <Button
          key="above"
          className="w-full items-start justify-start text-left"
          variant="ghost"
          onClick={() => setShowAbove(!showAbove)}
        >
          <ChainOfThoughtStep
            label={
              <span className="opacity-60">
                {showAbove
                  ? t.toolCalls.lessSteps
                  : t.toolCalls.moreSteps(
                      collapsibleAboveLastToolCallSteps.length,
                    )}
              </span>
            }
            icon={
              <ChevronUp
                className={cn(
                  "size-4 opacity-60 transition-transform duration-200",
                  showAbove ? "rotate-180" : "",
                )}
              />
            }
          ></ChainOfThoughtStep>
        </Button>
      )}
      {!replySteps &&
        (lastToolCallStep ??
          steps.some(
            (step) =>
              step.type === "assistantText" &&
              !belowLastReasoningSteps.has(step),
          )) && (
          <ChainOfThoughtContent className="px-4 pb-2">
            {(lastToolCallStep
              ? showAbove
                ? aboveLastToolCallSteps
                : aboveLastToolCallSteps.filter(
                    (step) => step.type === "assistantText",
                  )
              : steps.filter(
                  (step) =>
                    step.type === "assistantText" &&
                    !belowLastReasoningSteps.has(step),
                )
            ).flatMap(renderStep)}
            {lastToolCallStep && (
              <>
                {renderDebugSummary(
                  lastToolCallStep.messageId,
                  stepIndexByStep.get(lastToolCallStep) ?? -1,
                )}
                <FlipDisplay uniqueKey={lastToolCallStep.id ?? ""}>
                  {renderToolCall(lastToolCallStep, { isLast: true })}
                </FlipDisplay>
                {afterLastToolCallAssistantTextSteps
                  .filter((step) => !belowLastReasoningSteps.has(step))
                  .flatMap(renderStep)}
              </>
            )}
          </ChainOfThoughtContent>
        )}
      {replySteps &&
        steps
          .filter(
            (step) =>
              step.type === "assistantText" &&
              !belowLastReasoningSteps.has(step),
          )
          .flatMap(renderStep)}
      {lastReasoningStep && (
        <>
          {renderDebugSummary(
            lastReasoningStep.messageId,
            stepIndexByStep.get(lastReasoningStep) ?? -1,
          )}
          <Button
            key={lastReasoningStep.id}
            className="w-full items-start justify-start text-left"
            variant="ghost"
            onClick={() => setShowLastThinking(!showLastThinking)}
          >
            <div className="flex w-full items-center justify-between">
              <ChainOfThoughtStep
                className="font-normal"
                label={
                  <DebugStepLabel
                    label={t.common.thinking}
                    token={shouldInlineThinkingToken({
                      debugStep: lastReasoningDebugStep,
                      toolCallCount: lastReasoningStep.messageId
                        ? (toolCallCountByMessageId.get(
                            lastReasoningStep.messageId,
                          ) ?? 0)
                        : 0,
                      enabled: showTokenDebugSummaries,
                      thinkingLabel: t.common.thinking,
                      t,
                    })}
                  />
                }
                icon={LightbulbIcon}
              ></ChainOfThoughtStep>
              <div>
                <ChevronUp
                  className={cn(
                    "text-muted-foreground size-4",
                    showLastThinking ? "" : "rotate-180",
                  )}
                />
              </div>
            </div>
          </Button>
          {showLastThinking && (
            <ChainOfThoughtContent className="px-4 pb-2">
              <ChainOfThoughtStep
                key={lastReasoningStep.id}
                label={
                  <MarkdownContent
                    content={lastReasoningStep.reasoning ?? ""}
                    isLoading={isLoading}
                  />
                }
              ></ChainOfThoughtStep>
            </ChainOfThoughtContent>
          )}
          {belowLastReasoningAssistantTextSteps.length > 0 && (
            <ChainOfThoughtContent className="px-4 pb-2">
              {belowLastReasoningAssistantTextSteps.flatMap(renderStep)}
            </ChainOfThoughtContent>
          )}
        </>
      )}
      {conversation.agent && toolData.networkDenied.size > 0 && (
        <NetworkDenials hosts={[...toolData.networkDenied.keys()]} />
      )}
      {cards.length > 0 && <ReconnectCards cards={cards} />}
      <ServiceBlockCards messages={messages} />
      {threadId &&
        Array.from(suggestions.values(), (card) => (
          <SuggestedConnection
            key={JSON.stringify([threadId, card.callId])}
            card={card}
            threadId={threadId}
          />
        ))}
    </ChainOfThought>
  );
}

export const MessageGroup = memo(
  MessageGroupComponent,
  areMessageGroupPropsEqual,
);
MessageGroup.displayName = "MessageGroup";

function areMessageGroupPropsEqual(
  previous: MessageGroupProps,
  next: MessageGroupProps,
): boolean {
  if (next.isLoading) {
    return false;
  }
  return (
    previous.className === next.className &&
    Boolean(previous.isLoading) === Boolean(next.isLoading) &&
    Boolean(previous.deferBrowserPreviews) ===
      Boolean(next.deferBrowserPreviews) &&
    Boolean(previous.showTokenDebugSummaries) ===
      Boolean(next.showTokenDebugSummaries) &&
    previous.threadId === next.threadId &&
    previous.replySteps === next.replySteps &&
    sameReferences(previous.messages, next.messages) &&
    sameReferences(previous.tokenDebugSteps, next.tokenDebugSteps)
  );
}

function sameReferences<T>(
  previous: readonly T[] | undefined,
  next: readonly T[] | undefined,
): boolean {
  if (previous === next) {
    return true;
  }
  const previousItems = previous ?? [];
  const nextItems = next ?? [];
  return (
    previousItems.length === nextItems.length &&
    previousItems.every((item, index) => item === nextItems[index])
  );
}

function formatDebugToken(
  debugStep: TokenDebugStep,
  t: ReturnType<typeof useI18n>["t"],
) {
  return debugStep.usage
    ? `${formatTokenCount(debugStep.usage.totalTokens)} ${t.tokenUsage.label}`
    : t.tokenUsage.unavailableShort;
}

function shouldInlineThinkingToken({
  debugStep,
  toolCallCount,
  enabled,
  thinkingLabel,
  t,
}: {
  debugStep?: TokenDebugStep;
  toolCallCount: number;
  enabled: boolean;
  thinkingLabel: string;
  t: ReturnType<typeof useI18n>["t"];
}) {
  if (
    !enabled ||
    !debugStep ||
    debugStep.sharedAttribution ||
    toolCallCount > 0 ||
    debugStep.label !== thinkingLabel
  ) {
    return null;
  }

  return formatDebugToken(debugStep, t);
}

function DebugStepLabel({
  label,
  token,
}: {
  label: React.ReactNode;
  token?: string | null;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="min-w-0 flex-1">{label}</div>
      {token ? (
        <div className="text-muted-foreground shrink-0 font-mono text-[11px]">
          {token}
        </div>
      ) : null}
    </div>
  );
}

function browserToolLabel(
  name: string,
  args: Record<string, unknown>,
  t: ReturnType<typeof useI18n>["t"],
): string {
  switch (name) {
    case "browser_navigate":
      return typeof args.url === "string"
        ? t.toolCalls.browserNavigate(args.url)
        : t.toolCalls.browserNavigateGeneric;
    case "browser_click":
      return t.toolCalls.browserClick;
    case "browser_type":
      return t.toolCalls.browserType;
    case "browser_snapshot":
      return t.toolCalls.browserSnapshot;
    case "browser_get_text":
      return t.toolCalls.browserGetText;
    case "browser_back":
      return t.toolCalls.browserBack;
    case "browser_screenshot":
      return t.toolCalls.browserScreenshot;
    case "browser_close":
      return t.toolCalls.browserClose;
    default:
      return t.toolCalls.useTool(name);
  }
}

function ToolCall({
  suggestedName,
  id,
  runId,
  messageId,
  name,
  args: rawArgs,
  result,
  answered,
  isLast = false,
  isLoading = false,
  deferBrowserPreview = false,
  tokenDebugStep,
  browserView,
  libraryPath,
  threadId,
}: {
  id?: string;
  runId?: string;
  messageId?: string;
  suggestedName?: string;
  name: string;
  args: Record<string, unknown>;
  result?: string | Record<string, unknown>;
  answered?: boolean;
  isLast?: boolean;
  isLoading?: boolean;
  deferBrowserPreview?: boolean;
  tokenDebugStep?: TokenDebugStep;
  browserView?: BrowserViewMeta;
  libraryPath?: string;
  threadId?: string;
}) {
  const args =
    rawArgs && typeof rawArgs === "object" && !Array.isArray(rawArgs)
      ? rawArgs
      : {};
  const { t } = useI18n();
  const { setOpen, autoOpen, autoSelect, selectedArtifact, select } =
    useArtifacts();
  const conversation = useConversationFiles();
  const artifactViewsEnabled = !conversation.agent && !conversation.locked;
  const browserViewPanel = useMaybeBrowserView();
  const tokenLabel = tokenDebugStep
    ? formatDebugToken(tokenDebugStep, t)
    : null;
  const resolveLabel = (fallback: React.ReactNode) =>
    tokenDebugStep ? (
      <DebugStepLabel label={tokenDebugStep.label} token={tokenLabel} />
    ) : (
      fallback
    );
  const writeFilePath =
    (name === "write_file" || name === "str_replace") &&
    typeof args.path === "string"
      ? args.path
      : undefined;
  const writeFileArtifactUrl = writeFilePath
    ? buildWriteFileArtifactURL({
        filepath: writeFilePath,
        messageId,
        toolCallId: id,
      })
    : null;
  const autoOpenArtifactUrl =
    artifactViewsEnabled &&
    isLoading &&
    isLast &&
    autoOpen &&
    autoSelect &&
    writeFileArtifactUrl &&
    !result
      ? writeFileArtifactUrl
      : null;

  useEffect(() => {
    if (!autoOpenArtifactUrl || selectedArtifact === autoOpenArtifactUrl) {
      return;
    }

    const timeout = window.setTimeout(() => {
      select(autoOpenArtifactUrl, true);
      setOpen(true);
    }, 100);

    return () => window.clearTimeout(timeout);
  }, [autoOpenArtifactUrl, select, selectedArtifact, setOpen]);

  if (name === "suggest_connection" && suggestedName) {
    return (
      <ChainOfThoughtStep
        label={resolveLabel(
          fill(t.connections.suggest.line, { service: suggestedName }),
        )}
        icon={WrenchIcon}
      />
    );
  }
  if (name.startsWith("browser_")) {
    const shot = browserView?.screenshot;
    const previewUrl =
      shot && threadId ? resolveArtifactURL(shot, threadId) : undefined;
    const previewContent = (
      <>
        <img
          className="w-full object-contain"
          src={previewUrl}
          alt={browserView?.title ?? "browser view"}
          loading="lazy"
          decoding="async"
        />
        {browserView?.url && (
          <div className="text-muted-foreground bg-muted/40 truncate px-2 py-1 text-left text-[11px]">
            {browserView.url}
          </div>
        )}
      </>
    );
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(browserToolLabel(name, args, t))}
        icon={MonitorIcon}
      >
        {previewUrl &&
          !deferBrowserPreview &&
          (conversation.locked ? (
            <span
              title={conversation.sentence ?? undefined}
              aria-description={conversation.sentence ?? undefined}
            >
              {browserView?.title ?? t.toolCalls.browserScreenshot}
            </span>
          ) : conversation.agent ? (
            <a href={previewUrl} target="_blank" rel="noopener noreferrer">
              {previewContent}
            </a>
          ) : (
            <button
              type="button"
              className="border-border mt-1 block w-full max-w-md cursor-pointer overflow-hidden rounded-lg border"
              onClick={() => {
                if (!shot) {
                  return;
                }
                if (browserViewPanel) {
                  browserViewPanel.pushFrame({
                    screenshot: shot,
                    url: browserView?.url,
                    title: browserView?.title,
                  });
                  browserViewPanel.openPanel();
                } else {
                  select(shot);
                  setOpen(true);
                }
              }}
            >
              {previewContent}
            </button>
          ))}
      </ChainOfThoughtStep>
    );
  } else if (name === "web_search") {
    let label: React.ReactNode = t.toolCalls.searchForRelatedInfo;
    if (typeof args.query === "string") {
      label = t.toolCalls.searchOnWebFor(args.query);
    }
    const results = Array.isArray(result)
      ? result
      : typeof result === "object" && result !== null
        ? result.results
        : undefined;
    const sources = Array.isArray(results)
      ? results.filter(
          (
            item: unknown,
          ): item is {
            title: string;
            url: string;
            snippet?: unknown;
            content?: unknown;
          } =>
            typeof item === "object" &&
            item !== null &&
            "title" in item &&
            typeof item.title === "string" &&
            "url" in item &&
            typeof item.url === "string",
        )
      : [];
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(label)}
        icon={SearchIcon}
      >
        {sources.length > 0 && (
          <ul
            role="list"
            className="flex w-full min-w-0 list-none flex-col items-stretch gap-2"
          >
            {/* Tool args and results are model- or provider-controlled, so
                every tool link passes the same scheme allowlist as markdown
                links. Other schemes display as plain text. */}
            {sources.map((item, index) => {
              const displayUrl = item.url.replace(
                /[\u061C\u200E\u200F\u202A-\u202E\u2066-\u2069]/g,
                (character) => encodeURIComponent(character),
              );
              const displayTitle = item.title.trim() ? item.title : displayUrl;
              const summary =
                normalizeSearchResultSummary(item.snippet) ??
                normalizeSearchResultSummary(item.content);
              const displaySnippet =
                summary === null ? null : truncateSearchResultSummary(summary);
              return (
                <li
                  key={`${index}:${item.url}`}
                  className="block min-w-0 space-y-1 text-xs"
                >
                  {normalizeCitationUrl(item.url) ? (
                    <a
                      href={normalizeCitationUrl(item.url) ?? undefined}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={cn(
                        externalLinkClass,
                        "block min-w-0 [overflow-wrap:anywhere]",
                      )}
                    >
                      {displayTitle}
                    </a>
                  ) : (
                    <span className="break-words">{displayTitle}</span>
                  )}
                  <bdi
                    dir="ltr"
                    className="text-muted-foreground block min-w-0 [overflow-wrap:anywhere]"
                  >
                    {displayUrl}
                  </bdi>
                  {displaySnippet !== null && (
                    <div className="text-muted-foreground line-clamp-3 min-w-0 leading-5 [overflow-wrap:anywhere]">
                      {displaySnippet}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "image_search") {
    let label: React.ReactNode = t.toolCalls.searchForRelatedImages;
    if (typeof args.query === "string") {
      label = t.toolCalls.searchForRelatedImagesFor(args.query);
    }
    const results = (
      result as {
        results: {
          source_url: string;
          thumbnail_url: string;
          image_url: string;
          title: string;
        }[];
      }
    )?.results;
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(label)}
        icon={SearchIcon}
      >
        {Array.isArray(results) && (
          <ChainOfThoughtSearchResults>
            {Array.isArray(results) &&
              results.map((item) => (
                <Tooltip key={item.image_url} content={item.title}>
                  <a
                    className="size-24 overflow-hidden rounded-lg object-cover"
                    href={item.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <div className="bg-accent size-24">
                      <img
                        className="size-full object-cover"
                        src={item.thumbnail_url}
                        alt={item.title}
                        width={100}
                        height={100}
                      />
                    </div>
                  </a>
                </Tooltip>
              ))}
          </ChainOfThoughtSearchResults>
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "web_fetch") {
    const url = stringArg(args, "url");
    let title = url;
    if (typeof result === "string") {
      const potentialTitle = extractTitleFromMarkdown(result);
      if (potentialTitle && potentialTitle.toLowerCase() !== "untitled") {
        title = potentialTitle;
      }
    }
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(t.toolCalls.viewWebPage)}
        icon={GlobeIcon}
      >
        <ChainOfThoughtSearchResult>
          {url && (
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="cursor-pointer"
            >
              {title}
            </a>
          )}
        </ChainOfThoughtSearchResult>
      </ChainOfThoughtStep>
    );
  } else if (name === "ls") {
    const description =
      stringArg(args, "description") ?? t.toolCalls.listFolder;
    const path: string | undefined = stringArg(args, "path");
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(description)}
        icon={FolderOpenIcon}
      >
        {path && (
          <ChainOfThoughtSearchResult className="cursor-pointer">
            {path}
          </ChainOfThoughtSearchResult>
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "read_file") {
    const description = stringArg(args, "description") ?? t.toolCalls.readFile;
    const path = stringArg(args, "path");
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(description)}
        icon={BookOpenTextIcon}
      >
        {path && (
          <ChainOfThoughtSearchResult className="cursor-pointer">
            {path}
          </ChainOfThoughtSearchResult>
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "write_file" || name === "str_replace") {
    const description = stringArg(args, "description") ?? t.toolCalls.writeFile;

    return (
      <ChainOfThoughtStep
        key={id}
        className={
          writeFileArtifactUrl && artifactViewsEnabled
            ? "cursor-pointer"
            : undefined
        }
        label={resolveLabel(description)}
        icon={NotebookPenIcon}
        onClick={() => {
          if (!writeFileArtifactUrl || !artifactViewsEnabled) {
            return;
          }
          select(writeFileArtifactUrl);
          setOpen(true);
        }}
      >
        {writeFilePath && (
          <ChainOfThoughtSearchResult
            className={artifactViewsEnabled ? "cursor-pointer" : undefined}
          >
            {writeFilePath}
          </ChainOfThoughtSearchResult>
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "bash") {
    const description =
      stringArg(args, "description") ?? t.toolCalls.executeCommand;
    const command = stringArg(args, "command");
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(description)}
        icon={SquareTerminalIcon}
      >
        {command && (
          <CodeBlock
            className="mx-0 cursor-pointer border-none px-0"
            showLineNumbers={false}
            language="bash"
            code={command}
          />
        )}
      </ChainOfThoughtStep>
    );
  } else if (name === "ask_clarification") {
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(t.toolCalls.needYourHelp)}
        icon={MessageCircleQuestionMarkIcon}
      ></ChainOfThoughtStep>
    );
  } else if (name === "propose_assignment") {
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(t.toolCalls.proposeAssignment)}
        icon={ListTodoIcon}
      />
    );
  } else if (name === "show_web_page") {
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(t.toolCalls.showWebPage)}
        icon={ExternalLinkIcon}
      ></ChainOfThoughtStep>
    );
  } else if (name === "write_todos") {
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(t.toolCalls.writeTodos)}
        icon={ListTodoIcon}
      ></ChainOfThoughtStep>
    );
  } else if (conversation.agent && libraryPath) {
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(
          t.synths.files.savedBySynth(
            conversation.agent.name,
            libraryPath.split("/").at(-1) ?? libraryPath,
          ),
        )}
        icon={BookOpenTextIcon}
      />
    );
  } else {
    const description: string | undefined = stringArg(args, "description");
    return (
      <ChainOfThoughtStep
        key={id}
        label={resolveLabel(description ?? t.toolCalls.useTool(name))}
        description={
          conversation.agent && threadId && runId && id && answered ? (
            <ConnectionUse
              threadId={threadId}
              runId={runId}
              callId={id}
              name={conversation.agent.name}
            />
          ) : undefined
        }
        icon={WrenchIcon}
      ></ChainOfThoughtStep>
    );
  }
}

interface GenericCoTStep<T extends string = string> {
  id?: string;
  messageId?: string;
  type: T;
}

interface CoTReasoningStep extends GenericCoTStep<"reasoning"> {
  reasoning: string | null;
}

interface CoTToolCallStep extends GenericCoTStep<"toolCall"> {
  runId?: string;
  name: string;
  args: Record<string, unknown>;
  result?: string;
  /** Its own tool message arrived, with or without text. */
  answered?: true;
  failed?: true;
  /** Decoded from saved text, with no result to show that it happened. */
  unconfirmed?: true;
  browserView?: BrowserViewMeta;
  /** Where the synth's own save to the library put the file. */
  libraryPath?: string;
}

interface CoTAssistantTextStep extends GenericCoTStep<"assistantText"> {
  content: string;
}

type CoTStep = CoTAssistantTextStep | CoTReasoningStep | CoTToolCallStep;

interface BrowserViewMeta {
  screenshot: string;
  url?: string;
  title?: string;
}

function indexToolCallData(messages: Message[]) {
  const toolCallResults = new Map<string, string>();
  const failures = new Set<string>();
  const browserViews = new Map<string, BrowserViewMeta>();
  const networkDenied = new Map<string, { host: string; port: number }>();
  const libraryPaths = new Map<string, string>();

  for (const message of messages) {
    if (message.type !== "tool") {
      continue;
    }
    const artifact: unknown = Reflect.get(message, "artifact");
    const denied: unknown =
      artifact && typeof artifact === "object"
        ? Reflect.get(artifact, "sandbox_network_denied")
        : null;
    if (
      denied &&
      typeof denied === "object" &&
      typeof Reflect.get(denied, "host") === "string" &&
      Number.isInteger(Reflect.get(denied, "port"))
    ) {
      const host = Reflect.get(denied, "host") as string;
      if (!networkDenied.has(host))
        networkDenied.set(host, {
          host,
          port: Reflect.get(denied, "port") as number,
        });
    }
    if (!message.tool_call_id) continue;

    const toolCallId = message.tool_call_id;
    if (isErrorToolMessage(message)) failures.add(toolCallId);
    const libraryPath: unknown =
      artifact && typeof artifact === "object"
        ? Reflect.get(artifact, "library_path")
        : null;
    if (typeof libraryPath === "string" && libraryPath)
      libraryPaths.set(toolCallId, libraryPath);
    // Presence records a completed call even when its result has no text.
    if (!toolCallResults.get(toolCallId)) {
      toolCallResults.set(toolCallId, extractTextFromMessage(message));
    }

    if (!browserViews.has(toolCallId)) {
      const browserView = (
        message.additional_kwargs as
          | { browser_view?: BrowserViewMeta }
          | undefined
      )?.browser_view;
      if (browserView && typeof browserView.screenshot === "string") {
        browserViews.set(toolCallId, browserView);
      }
    }
  }

  return {
    browserViews,
    libraryPaths,
    toolCallResults,
    networkDenied,
    failures,
  };
}

function convertToSteps(
  messages: Message[],
  toolData = indexToolCallData(messages),
): CoTStep[] {
  const steps: CoTStep[] = [];
  const { browserViews, libraryPaths, toolCallResults, failures } = toolData;
  const repeated = repeatedToolCallIds(messages);
  for (const [messageIndex, message] of messages.entries()) {
    if (message.type === "ai") {
      // Reasoning precedes the answer text it produced, so it is pushed first:
      // step order is what the group renders in, and a message carrying both
      // would otherwise paint its answer above its own thinking (#4576).
      const reasoning = extractReasoningContentFromMessage(message);
      if (reasoning) {
        const step: CoTReasoningStep = {
          id: message.id,
          messageId: message.id,
          type: "reasoning",
          reasoning,
        };
        steps.push(step);
      }
      const content = extractContentFromMessage(message);
      if (content) {
        steps.push({
          id: `${message.id ?? `ai-${messageIndex}`}-content`,
          messageId: message.id,
          type: "assistantText",
          content,
        });
      }
      for (const tool_call of getToolCalls(message)) {
        if (tool_call.name === "task") {
          continue;
        }
        const step: CoTToolCallStep = {
          id: tool_call.id,
          messageId: message.id,
          type: "toolCall",
          runId: getMessageRunId(message),
          name: tool_call.name,
          args: tool_call.args,
        };
        const toolCallId = tool_call.id;
        if (toolCallId && !hasUnclearResult(message, tool_call, repeated)) {
          if (toolCallResults.has(toolCallId)) step.answered = true;
          if (failures.has(toolCallId)) step.failed = true;
          const toolCallResult = toolCallResults.get(toolCallId);
          if (toolCallResult) {
            try {
              const json = JSON.parse(toolCallResult);
              step.result = json;
            } catch {
              step.result = toolCallResult;
            }
          }
          step.browserView = browserViews.get(toolCallId);
          step.libraryPath = libraryPaths.get(toolCallId);
        }
        if (
          isDecodedToolCall(message, tool_call) &&
          (!step.answered || step.failed)
        )
          step.unconfirmed = true;
        steps.push(step);
      }
    }
  }
  return steps;
}
