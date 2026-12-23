import {
  CircleAlertIcon,
  CheckCircleIcon,
  ChevronUp,
  ClipboardListIcon,
  Loader2Icon,
  SparklesIcon,
  WrenchIcon,
  XCircleIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  ChainOfThought,
  ChainOfThoughtContent,
  ChainOfThoughtStep,
} from "@/components/ai-elements/chain-of-thought";
import { useConversationScroll } from "@/components/ai-elements/conversation";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { Button } from "@/components/ui/button";
import { ShineBorder } from "@/components/ui/shine-border";
import { useI18n } from "@/core/i18n/hooks";
import { hasToolCalls, withoutInlineReasoning } from "@/core/messages/utils";
import { useModels } from "@/core/models/hooks";
import { useTokenCounts } from "@/core/models/token-counts";
import {
  streamdownPluginsWithoutRawHtml,
  streamdownWordAnimation,
} from "@/core/streamdown";
import {
  SafeStreamdown,
  toStreamdownComponents,
} from "@/core/streamdown/components";
import { MessageHeading } from "@/core/streamdown/message-heading";
import { fetchSubtaskSteps } from "@/core/tasks/api";
import { useSubtask, useUpdateSubtask } from "@/core/tasks/context";
import { liveSubtaskKey } from "@/core/tasks/lifecycle";
import {
  formatSubtaskTokenUsage,
  interruptedResultText,
  resolveSubtaskModelLabel,
} from "@/core/tasks/presentation";
import { stepsForDisplay } from "@/core/tasks/steps";
import { computeNextSubtask } from "@/core/tasks/subtask-update";
import { explainLastToolCall } from "@/core/tools/utils";
import { cn } from "@/lib/utils";

import { CitationLink } from "../citations/citation-link";
import { FlipDisplay } from "../flip-display";

import { MarkdownContent } from "./markdown-content";

export function SubtaskCard({
  className,
  taskId,
  stateKey = taskId,
  liveRunId,
  threadId,
  runId,
  sharedCall = false,
  isLoading,
}: {
  className?: string;
  taskId: string;
  stateKey?: string;
  /** The run that streamed the dispatch, before history names it. */
  liveRunId?: string;
  threadId?: string;
  runId?: string;
  /** Another dispatch in this run may have the same call id. */
  sharedCall?: boolean;
  isLoading: boolean;
}) {
  const { t } = useI18n();
  const [collapsed, setCollapsed] = useState(true);
  const scroll = useConversationScroll();
  const warning = useRef<HTMLSpanElement>(null);
  const stored = useSubtask(stateKey)!;
  const eventRunId = runId ?? liveRunId;
  const live = useSubtask(liveSubtaskKey(eventRunId, taskId));
  // The stream may arrive before the dispatch renders. Preserve complete
  // live steps when a delayed history preview covers the same index. When the
  // call id is shared, the live record and any step history could be the other
  // task's, so the card keeps to what its own messages say.
  const task = sharedCall
    ? { ...stored, steps: undefined }
    : live && (eventRunId || isLoading)
      ? computeNextSubtask(live, stored, { stepSource: "history" }).next
      : stored;
  const { models } = useModels();
  const showsTokens = useTokenCounts() !== "off";
  const updateSubtask = useUpdateSubtask();
  const modelLabel = resolveSubtaskModelLabel(task.modelName, models);
  const tokenLabel = showsTokens
    ? formatSubtaskTokenUsage(task.usage)
    : undefined;
  const runtimeUsageLabel = showsTokens
    ? tokenLabel
      ? `${tokenLabel} ${t.tokenUsage.label}`
      : task.status === "in_progress"
        ? sharedCall
          ? undefined
          : t.tokenUsage.collecting
        : t.tokenUsage.unavailableShort
    : undefined;

  // The card shows the subagent's step timeline (#3779): its reasoning turns
  // (AI text) interleaved with the tools it ran (by name). See stepsForDisplay
  // for what is kept/dropped.
  const interrupted = task.stopReason === "model_stream_interrupted";
  const result = withoutInlineReasoning(
    interrupted ? interruptedResultText(task.result) : (task.result ?? ""),
  );
  const displaySteps = stepsForDisplay(
    task.steps,
    task.status,
    interrupted ? result : undefined,
  );

  // Backfill step history on expand for historical runs (#3779). Live runs
  // already have steps from SSE, so the `steps.length` guard skips the fetch.
  const stepsCount = task.steps?.length ?? 0;
  const backfilledRef = useRef(false);
  useEffect(() => {
    if (collapsed || sharedCall || backfilledRef.current || stepsCount > 0) {
      return;
    }
    if (!threadId || !runId) {
      return;
    }
    backfilledRef.current = true;
    fetchSubtaskSteps(threadId, runId, taskId)
      .then((steps) => {
        if (steps.length > 0) {
          updateSubtask({ id: stateKey, steps }, { stepSource: "history" });
        }
      })
      .catch(() => {
        // Allow a retry on the next expand if the fetch failed.
        backfilledRef.current = false;
      });
  }, [
    collapsed,
    sharedCall,
    stepsCount,
    threadId,
    runId,
    taskId,
    stateKey,
    updateSubtask,
  ]);

  const error = interrupted
    ? interruptedResultText(task.error?.trim())
    : task.error;
  const hasDistinctError =
    error && error !== task.stopReason && error !== t.interruptedReply.reason;
  const details =
    interrupted && [modelLabel, runtimeUsageLabel].filter(Boolean).join(" · ");
  const statusLabel = interrupted
    ? t.interruptedReply.label
    : t.subtasks[task.status];
  const icon = useMemo(() => {
    if (interrupted) return <CircleAlertIcon className="size-3" />;
    if (task.status === "completed") {
      return <CheckCircleIcon className="size-3" />;
    } else if (task.status === "failed") {
      return <XCircleIcon className="text-bad size-3" />;
    } else if (task.status === "in_progress") {
      return <Loader2Icon className="size-3 animate-spin" />;
    }
  }, [task.status, interrupted]);
  return (
    <ChainOfThought
      data-theme-part="card"
      className={cn("relative w-full gap-2 rounded-lg border py-0", className)}
      open={!collapsed}
    >
      <div
        className={cn(
          "ambilight z-[-1]",
          task.status === "in_progress" ? "enabled" : "",
        )}
      ></div>
      {task.status === "in_progress" && (
        <>
          <ShineBorder
            borderWidth={1.5}
            shineColor={["#A07CFE", "#FE8FB5", "#FFBE7B"]}
          />
        </>
      )}
      <div className="bg-background/95 @container flex w-full flex-col rounded-lg">
        <div className="flex w-full items-center justify-between p-0.5">
          <Button
            className="w-full items-start justify-start text-left"
            aria-expanded={!collapsed}
            variant="ghost"
            onClick={() => {
              if (collapsed && interrupted && scroll) {
                scroll.stopScroll();
                requestAnimationFrame(() =>
                  warning.current?.scrollIntoView({ block: "nearest" }),
                );
              }
              setCollapsed(!collapsed);
            }}
          >
            <div className="flex w-full items-center justify-between">
              <ChainOfThoughtStep
                className="min-w-24 flex-1 font-normal"
                label={
                  <span className="block truncate" title={task.description}>
                    {task.status === "in_progress" ? (
                      <Shimmer
                        as="span"
                        className="inline"
                        duration={3}
                        spread={3}
                      >
                        {task.description}
                      </Shimmer>
                    ) : (
                      task.description
                    )}
                  </span>
                }
                icon={<ClipboardListIcon />}
              ></ChainOfThoughtStep>
              <div className="flex min-w-0 items-center gap-1">
                {collapsed && (
                  <div
                    className={cn(
                      "text-muted-foreground flex min-w-0 items-center gap-1 text-xs font-normal",
                      task.status === "failed" ? "text-bad" : "",
                    )}
                  >
                    {modelLabel && (
                      <span
                        className={cn(
                          "max-w-32 truncate",
                          interrupted && "@max-md:hidden",
                        )}
                        title={modelLabel}
                      >
                        {modelLabel}
                      </span>
                    )}
                    {runtimeUsageLabel && (
                      <span
                        className={cn(
                          "max-w-28 truncate",
                          interrupted && "@max-md:hidden",
                        )}
                        title={runtimeUsageLabel}
                      >
                        {runtimeUsageLabel}
                      </span>
                    )}
                    {icon}
                    {interrupted ? (
                      <span className="shrink-0 font-medium">
                        {statusLabel}
                      </span>
                    ) : (
                      <FlipDisplay
                        className="max-w-[420px] truncate pb-1"
                        uniqueKey={task.latestMessage?.id ?? ""}
                      >
                        {task.status === "in_progress" &&
                        task.latestMessage &&
                        hasToolCalls(task.latestMessage)
                          ? explainLastToolCall(task.latestMessage, t)
                          : statusLabel}
                      </FlipDisplay>
                    )}
                  </div>
                )}
                <ChevronUp
                  className={cn(
                    "text-muted-foreground size-4",
                    !collapsed ? "" : "rotate-180",
                  )}
                />
              </div>
            </div>
          </Button>
        </div>
        <ChainOfThoughtContent className="px-4 pb-4">
          {interrupted && (
            <ChainOfThoughtStep
              label={
                // Leave room for the scroll-to-bottom control as the panel opens.
                <span ref={warning} className="scroll-mb-20">
                  {t.interruptedReply.reason}
                </span>
              }
              icon={<CircleAlertIcon className="size-4" />}
            />
          )}
          {details && (
            <p className="text-muted-foreground text-xs wrap-anywhere @md:hidden">
              {details}
            </p>
          )}
          {task.prompt && (
            <ChainOfThoughtStep
              label={
                <SafeStreamdown
                  {...streamdownPluginsWithoutRawHtml}
                  animated={streamdownWordAnimation}
                  components={toStreamdownComponents({
                    a: CitationLink,
                    h1: MessageHeading,
                  })}
                  isAnimating={isLoading}
                >
                  {task.prompt}
                </SafeStreamdown>
              }
            ></ChainOfThoughtStep>
          )}
          {displaySteps.map((step, i) => {
            const isLast = i === displaySteps.length - 1;
            // Older failures may have only a timeline step and no saved brief.
            let text = step.text;
            if (
              interrupted &&
              task.status === "failed" &&
              isLast &&
              step.kind === "ai"
            ) {
              text = interruptedResultText(text);
              if (!text) return null;
            }
            const isLastWhileRunning = task.status === "in_progress" && isLast;
            const icon = isLastWhileRunning ? (
              <Loader2Icon className="size-4 animate-spin" />
            ) : step.kind === "tool" ? (
              <WrenchIcon className="size-4" />
            ) : (
              <SparklesIcon className="size-4" />
            );
            return (
              <ChainOfThoughtStep
                key={`${step.message_index}-${i}`}
                label={
                  step.kind === "tool" ? (
                    (step.tool_name ?? statusLabel)
                  ) : (
                    <div className="text-muted-foreground line-clamp-3 text-sm">
                      <MarkdownContent content={text} isLoading={false} />
                    </div>
                  )
                }
                icon={icon}
              />
            );
          })}
          {task.status === "completed" && !interrupted && (
            <ChainOfThoughtStep
              label={t.subtasks.completed}
              icon={<CheckCircleIcon className="size-4" />}
            />
          )}
          {(task.status === "completed" || interrupted) && result && (
            <ChainOfThoughtStep
              className="wrap-anywhere"
              label={<MarkdownContent content={result} isLoading={false} />}
            />
          )}
          {task.status === "failed" && (!interrupted || hasDistinctError) && (
            <ChainOfThoughtStep
              label={<div className="text-bad">{error}</div>}
              icon={<XCircleIcon className="text-bad size-4" />}
            />
          )}
        </ChainOfThoughtContent>
      </div>
    </ChainOfThought>
  );
}
