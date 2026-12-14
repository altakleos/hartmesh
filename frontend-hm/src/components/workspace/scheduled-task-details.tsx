"use client";

import {
  CheckIcon,
  ChevronRightIcon,
  PauseIcon,
  PlayIcon,
  CircleAlertIcon,
  ClockIcon,
  OctagonIcon,
} from "lucide-react";
import Link from "next/link";
import {
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import {
  scheduleSentenceStart,
  taskTimeFormat,
} from "@/components/workspace/scheduled-task-list";
import { useI18n } from "@/core/i18n/hooks";
import {
  scheduledTaskOverviewTranslations,
  type ScheduledTaskOverviewCopy,
} from "@/core/i18n/locales/scheduled-task-overview";
import { parseCron } from "@/core/scheduled-tasks/cron";
import { scheduledTaskErrorReason } from "@/core/scheduled-tasks/presentation";
import {
  describeTaskSchedule,
  taskState,
} from "@/core/scheduled-tasks/task-overview";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";
import { pathOfThread } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

function explainFailure(
  error: string | null | undefined,
  copy: ScheduledTaskOverviewCopy,
  product: string,
  provider: string | undefined,
) {
  const reason = error ? scheduledTaskErrorReason(error) : undefined;
  const { advice, why } = copy;
  switch (reason) {
    case "restarted":
    case "lease_lost":
      return { sentence: why.restart(product), next: advice.runNow };
    case "interrupted":
    case "stopped_early":
      return { sentence: why.interrupted, next: advice.runNow };
    case "queue_timeout":
      return { sentence: why.queue_timeout, next: advice.runNow };
    case "paused_while_queued":
      return { sentence: why.paused_while_queued };
    case "sandbox_capacity_exceeded":
      return {
        sentence: why.sandbox_capacity_exceeded(product),
        next: advice.runNow,
      };
    case "loop_capped":
      return { sentence: why.loop_capped, next: advice.precise };
    case "token_capped":
      return { sentence: why.token_capped, next: advice.less };
    case "safety_capped":
      return { sentence: why.safety_capped(product), next: advice.check };
    case "model_length_capped":
      return { sentence: why.model_length_capped, next: advice.shorter };
    case "subagent_limit_capped":
      return { sentence: why.subagent_limit_capped, next: advice.less };
    case "time_limit": {
      const duration = error?.match(
        /^the task did not finish within (.*?);/,
      )?.[1];
      if (duration)
        return { sentence: why.time_limit(duration), next: advice.less };
      break;
    }
    case "end_reached":
    case "deleted_while_queued":
      return { sentence: "" };
  }
  if (
    error &&
    /^(?:(?:target |reuse |originating )?conversation|(?:target |reuse )?thread(?: [a-z0-9_-]+)?) (?:is missing|not found|no longer exists)$/i.test(
      error,
    )
  ) {
    return { sentence: why.conversation_gone, next: advice.editPlace };
  }
  return {
    sentence: why.unknown,
    next: advice.unknown(provider ?? advice.admin),
    detail: error,
  };
}

type TaskAction =
  | "run"
  | "pause"
  | "resume"
  | "edit"
  | "again"
  | "copy"
  | "delete";

export function TaskOverviewActions({
  task,
  runId,
  schedulerAllows,
  resumeLimit,
  actionPending,
  activate,
  focusOpen,
  focusResume,
}: {
  task: ScheduledTask;
  runId: string | null;
  schedulerAllows: boolean;
  resumeLimit: string | null;
  actionPending: boolean;
  activate: (action: TaskAction) => void;
  focusOpen: RefObject<HTMLAnchorElement | null>;
  focusResume: RefObject<HTMLButtonElement | null>;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const state = taskState(task);
  const open =
    state === "running" ||
    state === "repeatFailure" ||
    state === "stoppedItself" ||
    state === "goalPause" ||
    state === "done" ||
    state === "finished" ||
    state === "failedOnce";
  const openConversation = open && runId && (
    <Button variant="outline" asChild>
      <Link ref={focusOpen} href={pathOfThread(runId)}>
        {copy.openConversation}
      </Link>
    </Button>
  );
  return (
    <div className="flex flex-wrap items-center gap-2">
      {schedulerAllows &&
        (state === "repeatFailure" ||
          state === "failedOnce" ||
          state === "didNotRun") && (
          <Button
            variant="outline"
            disabled={actionPending}
            onClick={() => activate("run")}
          >
            {copy.runNow}
          </Button>
        )}
      {state !== "failedOnce" && openConversation}
      {(state === "goalPause" || state === "schedulePause") && (
        <Button variant="outline" onClick={() => activate("edit")}>
          {t.scheduledTasks.actions.edit}
        </Button>
      )}
      {(state === "paused" ||
        state === "stoppedItself" ||
        state === "goalPause") && (
        <>
          <Button
            ref={focusResume}
            disabled={actionPending || Boolean(resumeLimit)}
            aria-describedby={resumeLimit ? "schedule-resume-limit" : undefined}
            onClick={() => activate("resume")}
          >
            {t.scheduledTasks.actions.resume}
          </Button>
          {resumeLimit && (
            <p id="schedule-resume-limit" className="w-full text-sm">
              {resumeLimit}
            </p>
          )}
        </>
      )}
      {(state === "done" ||
        state === "failedOnce" ||
        state === "didNotRun") && (
        <Button variant="outline" onClick={() => activate("again")}>
          {copy.scheduleAgain}
        </Button>
      )}
      {state === "failedOnce" && openConversation}
    </div>
  );
}

export function ScheduledTaskDetails({
  task,
  history,
  hasOlder,
  showOlder,
  heading,
  focusStatus,
  stateOverride,
  manualStartedAt,
  schedulerNotice,
  refusal,
  actions,
  footer,
  conversationTitle,
  administrator,
  provider,
}: {
  task: ScheduledTask;
  history: ScheduledTaskRun[];
  hasOlder: boolean;
  showOlder: () => void;
  heading: RefObject<HTMLHeadingElement | null>;
  focusStatus?: RefObject<HTMLDivElement | null>;
  stateOverride?: ReactNode;
  manualStartedAt?: string;
  schedulerNotice?: ReactNode;
  refusal?: ReactNode;
  actions: ReactNode;
  footer: ReactNode;
  conversationTitle: string | null;
  administrator: boolean;
  provider?: string;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const { day, clock, when, place } = taskTimeFormat(task, locale, copy);
  const [showPrompt, setShowPrompt] = useState(false);
  const [promptOverflow, setPromptOverflow] = useState(false);
  const promptRef = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    const prompt = promptRef.current;
    if (!prompt || showPrompt) return;
    const update = () =>
      setPromptOverflow(prompt.scrollHeight > prompt.clientHeight);
    const observer = new ResizeObserver(update);
    observer.observe(prompt);
    update();
    return () => observer.disconnect();
  }, [showPrompt, task.prompt]);
  const rowRefs = useRef(new Map<string, HTMLElement>());
  const newRowIndex = useRef<number | null>(null);
  const state = taskState(task);
  const latestScheduledFailure = history.find(
    (row) =>
      row.trigger === "scheduled" &&
      (row.status === "failed" || row.status === "interrupted"),
  );
  const scheduledStatus = task.latest_scheduled_run?.status;
  const previousScheduleFailed =
    scheduledStatus === "failed" || scheduledStatus === "interrupted";
  const failureTime = previousScheduleFailed
    ? (latestScheduledFailure?.started_at ??
      latestScheduledFailure?.scheduled_for ??
      task.latest_scheduled_run?.finished_at ??
      task.last_run_at)
    : null;
  const lastTime = task.last_run_at ? when(task.last_run_at) : "";
  const nextTime = task.next_run_at ? when(task.next_run_at) : "";
  const message = explainFailure(
    previousScheduleFailed
      ? (latestScheduledFailure?.error ?? task.latest_scheduled_run?.error)
      : task.last_error,
    copy,
    t.pages.appName,
    provider,
  );
  const latestManual = history.find(
    (row) => row.trigger === "manual" && row.status === "success",
  );
  const executing = history.find(
    (row) => row.status === "running" || row.status === "launching",
  );
  const nowDue =
    task.next_run_at &&
    Math.abs(Date.parse(task.next_run_at) - Date.now()) < 60_000;
  const manualRun = executing
    ? executing.trigger === "manual"
    : Boolean(manualStartedAt);
  const showState = !schedulerNotice || state !== "next" || stateOverride;
  const [headline, supporting] = (() => {
    switch (state) {
      case "next":
        return nowDue
          ? [copy.dueNow]
          : [
              nextTime &&
                (task.schedule_type === "once"
                  ? copy.runsOnce(nextTime)
                  : copy.runsNext(nextTime)),
              lastTime
                ? task.latest_scheduled_run?.status === "failed" ||
                  task.latest_scheduled_run?.status === "interrupted"
                  ? copy.lastFailed(lastTime)
                  : copy.lastDone(lastTime)
                : copy.hasNotRun,
            ];
      case "repeatFailure": {
        const manualTime =
          latestManual?.started_at ?? latestManual?.scheduled_for;
        return [
          failureTime ? copy.failedAt(when(failureTime)) : copy.repeatFailure,
          [
            message.sentence,
            message.next,
            nextTime && copy.againAt(nextTime),
            manualTime &&
              failureTime &&
              Date.parse(manualTime) > Date.parse(failureTime) &&
              copy.manualDone(when(manualTime)),
          ]
            .filter(Boolean)
            .join(" "),
        ];
      }
      case "waiting":
        return [copy.waitingFull, copy.waitingPause];
      case "running": {
        const started =
          executing?.started_at ?? executing?.scheduled_for ?? manualStartedAt;
        return [
          copy.running + ".",
          started &&
            (manualRun
              ? copy.manualStart(clock(started))
              : copy.runningAt(clock(started))),
        ];
      }
      case "paused":
        return [copy.pausedFull];
      case "stoppedItself":
        return [
          lastTime ? copy.selfAt(lastTime) : copy.stoppedItself,
          task.stop_condition && copy.selfCondition(task.stop_condition),
        ];
      case "goalPause":
        return [
          copy.goalPause(
            t.pages.appName,
            task.last_run_at ? day(task.last_run_at) : "",
          ),
        ];
      case "schedulePause":
        return [copy.badSchedule(t.pages.appName)];
      case "done":
        return [lastTime ? copy.doneAt(lastTime) : copy.ended.success];
      case "finished":
        return [
          task.max_runs != null &&
          (task.automatic_runs_used ?? 0) >= task.max_runs
            ? copy.finishedRuns(task.max_runs)
            : copy.finishedEnd,
        ];
      case "failedOnce":
        return [
          lastTime ? copy.failedAt(lastTime) : copy.ended.failed,
          [message.sentence, copy.onceOnly].filter(Boolean).join(" "),
        ];
      case "didNotRun":
        return [
          copy.didNotRun,
          [message.sentence, copy.onceOnly].filter(Boolean).join(" "),
        ];
    }
  })();

  useLayoutEffect(() => {
    const index = newRowIndex.current;
    if (index === null) return;
    const row = history[index];
    if (!row) return;
    rowRefs.current.get(row.id)?.focus();
    newRowIndex.current = null;
  }, [history]);

  const monthDay =
    task.schedule_type === "cron" && typeof task.schedule_spec.cron === "string"
      ? parseCron(task.schedule_spec.cron).parts.dayOfMonth
      : undefined;
  const bounds = [
    task.max_runs,
    task.end_at,
    task.stop_condition,
    task.goal_objective,
  ].some(Boolean);
  const failureTone = state === "repeatFailure" || state === "failedOnce";
  const warning =
    state === "goalPause" || state === "schedulePause" || state === "didNotRun";
  const successTone =
    state === "stoppedItself" || state === "done" || state === "finished";
  const StatusIcon =
    failureTone || warning
      ? CircleAlertIcon
      : successTone
        ? CheckIcon
        : state === "paused"
          ? PauseIcon
          : state === "running"
            ? PlayIcon
            : ClockIcon;
  return (
    <div
      data-testid="scheduled-task-detail"
      className="mx-auto flex h-full min-h-0 w-full max-w-3xl flex-col"
    >
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain px-4 py-5">
        <h2
          ref={heading}
          tabIndex={-1}
          className="text-xl font-semibold wrap-anywhere"
        >
          {task.title}
        </h2>
        {schedulerNotice}
        {showState && (
          <div
            className={cn(
              "relative space-y-2 rounded-lg border p-3 pl-10 wrap-anywhere",
              failureTone
                ? "border-bad/40 bg-bad-bg"
                : warning
                  ? "border-warn/45 bg-warn-bg"
                  : successTone
                    ? "bg-ok-bg border-transparent"
                    : "bg-accent border-transparent",
            )}
          >
            <StatusIcon
              className={cn(
                "absolute top-3 left-3 size-4",
                failureTone
                  ? "text-bad"
                  : warning
                    ? "text-warn"
                    : "text-primary",
              )}
              aria-hidden
            />
            <div
              role="status"
              ref={focusStatus}
              tabIndex={-1}
              className="space-y-1"
            >
              {stateOverride ?? (
                <>
                  {headline && <p className="font-bold">{headline}</p>}
                  {supporting && <p className="text-sm">{supporting}</p>}
                  {(state === "running" || state === "waiting") &&
                    failureTime &&
                    manualRun && (
                      <p className="text-sm">
                        {copy.failedAt(when(failureTime))}
                      </p>
                    )}
                </>
              )}
            </div>
            {administrator &&
              (failureTone || state === "didNotRun") &&
              message.detail && (
                <p className="text-muted-foreground text-sm">
                  {copy.detail(message.detail)}
                </p>
              )}
            {actions}
          </div>
        )}
        {refusal}
        <section className="space-y-2">
          <h3 className="font-semibold">{copy.what}</h3>
          <p
            ref={promptRef}
            className={cn(
              "text-sm wrap-anywhere whitespace-pre-wrap",
              !showPrompt && "line-clamp-6",
            )}
          >
            {task.prompt}
          </p>
          {!showPrompt && promptOverflow && (
            <Button variant="outline" onClick={() => setShowPrompt(true)}>
              {copy.showAllPrompt}
            </Button>
          )}
        </section>
        <section className="space-y-2 text-sm">
          <h3 className="text-base font-semibold">{copy.when}</h3>
          <p className="wrap-anywhere">
            {describeTaskSchedule(task, locale, copy.schedule, when)}
          </p>
          <p className="text-muted-foreground">{copy.inZone(place)}</p>
          {monthDay && monthDay > 28 && <p>{copy.shortestMonth(monthDay)}</p>}
          {task.max_runs && (
            <p>
              {state === "finished" &&
              (task.automatic_runs_used ?? 0) >= task.max_runs
                ? copy.allRunsUsed(task.max_runs)
                : copy.stopsAfter(task.max_runs, task.automatic_runs_used ?? 0)}
            </p>
          )}
          {task.end_at && <p>{copy.stopsOn(day(task.end_at))}</p>}
          {task.stop_condition && (
            <p className="wrap-anywhere">
              {copy.stopsWhen(task.stop_condition)}
            </p>
          )}
          {task.goal_objective && (
            <p className="wrap-anywhere">{copy.goal(task.goal_objective)}</p>
          )}
          {bounds && <p>{copy.conversationBounds(t.pages.appName)}</p>}
        </section>
        <section className="space-y-2 text-sm">
          <h3 className="text-base font-semibold">{copy.where}</h3>
          {task.context_mode === "fresh_thread_per_run" ? (
            <p>{copy.fresh}</p>
          ) : task.thread_id && conversationTitle ? (
            <p className="wrap-anywhere">
              {copy.reuseBefore}
              <Link
                className="control-target inline-flex min-h-11 items-center underline"
                href={pathOfThread(task.thread_id)}
              >
                {conversationTitle}
              </Link>
              {copy.reuseAfter}
            </p>
          ) : (
            <p>{copy.reuseGone}</p>
          )}
        </section>
        <section className="space-y-2" data-testid="scheduled-task-runs">
          <h3 className="font-semibold">{copy.history}</h3>
          {!history.length && (
            <p className="text-muted-foreground text-sm">{copy.hasNotRun}</p>
          )}
          <ul className="divide-y" data-testid="scheduled-task-run-list">
            {history.map((run) => {
              const label = scheduleSentenceStart(
                when(run.started_at ?? run.scheduled_for),
                locale,
              );
              const result = copy.ended[run.status];
              const reason = explainFailure(
                run.error,
                copy,
                t.pages.appName,
                provider,
              );
              const body =
                run.status === "failed" ||
                run.status === "interrupted" ||
                run.status === "skipped"
                  ? reason.sentence
                  : run.summary;
              const Icon =
                run.status === "success"
                  ? CheckIcon
                  : run.status === "interrupted" || run.status === "skipped"
                    ? OctagonIcon
                    : run.status === "failed" || run.status === "unmet"
                      ? CircleAlertIcon
                      : ClockIcon;
              const content = (
                <>
                  <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
                  <span className="min-w-0 wrap-anywhere">
                    <span className="block font-medium">{label}</span>
                    <span>
                      {result} {run.trigger === "manual" && copy.manual}
                    </span>
                    {body && (
                      <span className="text-muted-foreground line-clamp-2">
                        {body}
                      </span>
                    )}
                    {administrator &&
                      reason.detail &&
                      body === reason.sentence && (
                        <span className="text-muted-foreground block">
                          {copy.detail(reason.detail)}
                        </span>
                      )}
                  </span>
                </>
              );
              const className = cn(
                "flex min-h-11 gap-2 py-2 text-sm",
                run.status === "failed" && "text-bad",
              );
              return (
                <li key={run.id}>
                  {run.thread_id && (run.started_at || run.run_id) ? (
                    <Link
                      ref={(node) => {
                        if (node) rowRefs.current.set(run.id, node);
                      }}
                      className={className}
                      aria-label={copy.openHistory(label, result)}
                      href={pathOfThread(run.thread_id)}
                    >
                      {content}
                      <ChevronRightIcon
                        aria-hidden
                        className="text-muted-foreground ml-auto size-4 shrink-0 self-center"
                      />
                    </Link>
                  ) : (
                    <div
                      ref={(node) => {
                        if (node) rowRefs.current.set(run.id, node);
                      }}
                      tabIndex={-1}
                      className={className}
                    >
                      {content}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
          {hasOlder && (
            <Button
              variant="outline"
              onClick={() => {
                newRowIndex.current = history.length;
                showOlder();
              }}
            >
              {copy.showOlder}
            </Button>
          )}
        </section>
      </div>
      {footer}
    </div>
  );
}
