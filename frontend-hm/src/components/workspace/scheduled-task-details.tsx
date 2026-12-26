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
  useId,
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
import { dayText } from "@/core/agent-instances/dates";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { parseCron } from "@/core/scheduled-tasks/cron";
import { explainFailure } from "@/core/scheduled-tasks/failure";
import {
  describeTaskSchedule,
  type taskOverview,
} from "@/core/scheduled-tasks/task-overview";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";
import { useComingTime } from "@/core/tasks/coming-time";
import { interruptedResultText } from "@/core/tasks/presentation";
import { pathOfThread } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

type TaskAction =
  | "run"
  | "pause"
  | "resume"
  | "edit"
  | "again"
  | "copy"
  | "delete";

const UNDER_WAY: string[] = ["queued", "launching", "running"];
/** What the last time came to, if it came to an answer. One at work has none yet. */
export function newestAnswer(history: ScheduledTaskRun[]) {
  const last = history.find(({ status }) => !UNDER_WAY.includes(status));
  return last?.summary &&
    last.thread_id &&
    (last.status === "success" ||
      // A reply that broke off is told as a failure.
      (last.status === "unmet" && last.error !== "model_stream_interrupted"))
    ? last
    : null;
}

const inOrder = (runsFirst: boolean, task: ReactNode, runs: ReactNode) =>
  runsFirst ? [runs, task] : [task, runs];

function TheTask({ card, children }: { card: boolean; children: ReactNode }) {
  return card ? (
    <div
      data-theme-part="card"
      className="border-border bg-card space-y-5 rounded-xl border p-4"
    >
      {children}
    </div>
  ) : (
    children
  );
}

export function TaskOverviewActions({
  overview,
  arranged = false,
  shownBelow,
  runId,
  schedulerAllows,
  resumeLimit,
  actionPending,
  activate,
  focusOpen,
  focusResume,
}: {
  overview: ReturnType<typeof taskOverview>;
  /** On a page that looks like that of a synth's task. */
  arranged?: boolean;
  /** The conversation that can be opened at the answer beneath. */
  shownBelow?: string | null;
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
  const { state, review } = overview;
  const open =
    review !== null ||
    state === "running" ||
    state === "repeatFailure" ||
    state === "stoppedItself" ||
    state === "goalPause" ||
    state === "done" ||
    state === "finished" ||
    state === "failedOnce";
  const threadId = review ? review.threadId : runId;
  const edit = state === "goalPause" || state === "schedulePause";
  const resume =
    state === "paused" || state === "stoppedItself" || state === "goalPause";
  const openConversation = open && threadId && threadId !== shownBelow && (
    <Button
      variant={review && (edit || resume) ? "default" : "outline"}
      asChild
    >
      <Link ref={focusOpen} href={pathOfThread(threadId)}>
        {copy.openConversation}
      </Link>
    </Button>
  );
  return (
    <div className="flex flex-wrap items-center gap-2">
      {!review &&
        schedulerAllows &&
        (state === "repeatFailure" ||
          state === "failedOnce" ||
          state === "didNotRun") && (
          <Button
            variant={arranged ? "default" : "outline"}
            disabled={actionPending}
            onClick={() => activate("run")}
          >
            {copy.runNow}
          </Button>
        )}
      {state !== "failedOnce" && openConversation}
      {edit && (
        <Button variant="outline" onClick={() => activate("edit")}>
          {t.scheduledTasks.actions.edit}
        </Button>
      )}
      {resume && (
        <>
          <Button
            ref={focusResume}
            variant={review ? "outline" : "default"}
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
      {!review &&
        (state === "done" ||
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
  overview,
  history,
  hasOlder,
  olderFailed,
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
  titleFailed,
  historyPending,
  retryHistory,
  administrator,
  provider,
  arranged,
}: {
  /** In the order of a synth's task. Without it the page stays as released. */
  arranged?: { focusOpen: RefObject<HTMLAnchorElement | null> };
  task: ScheduledTask;
  overview: ReturnType<typeof taskOverview>;
  history: ScheduledTaskRun[];
  hasOlder: boolean;
  olderFailed?: boolean;
  showOlder: () => void;
  heading: RefObject<HTMLHeadingElement | null>;
  focusStatus?: RefObject<HTMLDivElement | null>;
  stateOverride?: ReactNode;
  manualStartedAt?: string;
  schedulerNotice?: ReactNode;
  refusal?: ReactNode;
  actions: ReactNode;
  footer: ReactNode;
  conversationTitle: string | null | undefined;
  titleFailed?: boolean;
  historyPending?: boolean;
  retryHistory?: () => void;
  administrator: boolean;
  provider?: string;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const { day, clock, when, place } = taskTimeFormat(task, locale, copy);
  const at = useComingTime()(task.next_run_at);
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
  const historyId = useId();
  const rowRefs = useRef(new Map<string, HTMLElement>());
  const historyHeading = useRef<HTMLHeadingElement>(null);
  const newRowIndex = useRef<number | null>(null);
  const { latest, failureTime, failed, recovered, state, error, review } =
    overview;
  const answer = arranged ? newestAnswer(history) : null;
  const lastTime = task.last_run_at ? when(task.last_run_at) : "";
  const resultTime = latest ? when(latest.time) : "";
  const nextTime = at ? when(at) : "";
  const message = explainFailure(error, copy, t, provider, locale);
  const hasRun =
    task.last_run_at != null ||
    task.run_count > 0 ||
    task.latest_scheduled_run != null ||
    history.length > 0;
  const lastResult = failed
    ? [copy.lastFailed(resultTime), message.sentence, message.next]
        .filter(Boolean)
        .join(" ")
    : latest
      ? copy.lastDone(resultTime)
      : !hasRun
        ? copy.hasNotRun
        : null;
  const executing = history.find(
    (row) => row.status === "running" || row.status === "launching",
  );
  const nowDue =
    task.next_run_at &&
    Math.abs(Date.parse(task.next_run_at) - Date.now()) < 60_000;
  const manualRun = executing
    ? executing.trigger === "manual"
    : Boolean(manualStartedAt);
  const showState =
    !schedulerNotice ||
    state !== "next" ||
    Boolean(stateOverride) ||
    review !== null;
  // A schedule can pause or reach its end even when its last reply cuts off.
  const showScheduleState =
    !review || task.status === "paused" || state === "finished";
  const reviewAdvice =
    review &&
    [
      message.sentence,
      message.next,
      !schedulerNotice &&
        (state === "repeatFailure" || state === "next") &&
        nextTime &&
        (task.schedule_type === "once"
          ? copy.runsOnce(nextTime)
          : copy.runsNext(nextTime)),
      state === "failedOnce" && copy.onceOnly,
      recovered && copy.manualDone(resultTime),
    ]
      .filter(Boolean)
      .join(" ");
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
              lastResult,
            ];
      case "repeatFailure": {
        return [
          failed
            ? copy.lastFailed(resultTime)
            : failureTime
              ? copy.failedAt(when(failureTime))
              : copy.repeatFailure,
          [
            message.sentence,
            message.next,
            nextTime && copy.againAt(nextTime),
            recovered && copy.manualDone(resultTime),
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
          // The interruption already shows the occurrence time. The stop
          // marker does not say when the agent requested the pause.
          lastTime && !review ? copy.selfAt(lastTime) : copy.stoppedItself,
          task.stop_condition && copy.selfCondition(task.stop_condition),
        ];
      case "goalPause":
        if (review && latest?.trigger === "manual") {
          // The manual trial started after the pause and has its own date.
          return [
            copy.autoPaused(t.pages.appName),
            t.scheduledTasks.outcome.errors.consecutive_unmet,
          ];
        }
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
        // A task edit changes updated_at. Only a single configured bound identifies the cause.
        if (task.end_at && task.max_runs != null) return [copy.scheduleEnded];
        if (task.end_at) return [copy.finishedEnd];
        if (
          task.max_runs != null &&
          (task.automatic_runs_used ?? 0) >= task.max_runs
        )
          return [copy.finishedRuns(task.max_runs)];
        // A newer interrupted trial can arrive before a stale task summary refreshes.
        return [review ? null : copy.scheduleEnded];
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
  const failureTone =
    review !== null || state === "repeatFailure" || state === "failedOnce";
  // The box says the same as the one of a synth's task, and looks the same.
  const [lead, rest] = arranged ? [] : ["font-bold", "text-sm"];
  // What stands above, in the box or as the answer, is no time before it.
  const told =
    failed && failureTone
      ? history.find(
          ({ status }) => status !== "skipped" && !UNDER_WAY.includes(status),
        )
      : answer;
  const before = arranged
    ? history.filter((run) => run !== told && !UNDER_WAY.includes(run.status))
    : history;
  const noneBefore =
    !!arranged &&
    !before.length &&
    !historyPending &&
    !retryHistory &&
    !hasOlder;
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
      className={cn(
        "mx-auto flex h-full min-h-0 w-full flex-col",
        arranged ? "max-w-2xl" : "max-w-3xl",
      )}
    >
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain px-4 py-5">
        <h2
          ref={heading}
          tabIndex={-1}
          className="text-xl font-semibold wrap-anywhere"
        >
          {task.title}
        </h2>
        {arranged && (
          <p className="text-muted-foreground -mt-3.5 text-sm">
            {t.pages.appName} ·{" "}
            {taskPageTranslations(locale).made(
              dayText(task.created_at, locale),
            )}
          </p>
        )}
        {schedulerNotice}
        {showState && (
          <div
            className={cn(
              "relative wrap-anywhere",
              arranged
                ? "space-y-3 rounded-xl p-4 pl-11"
                : "space-y-2 rounded-lg border p-3 pl-10",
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
                "absolute",
                arranged ? "top-4.5 left-4 size-5" : "top-3 left-3 size-4",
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
              {stateOverride && !review ? (
                stateOverride
              ) : (
                <>
                  {review && (
                    <>
                      <p className={lead}>
                        {review.time
                          ? copy.failedAt(when(review.time))
                          : copy.repeatFailure}
                      </p>
                      <p className={rest}>{reviewAdvice}</p>
                    </>
                  )}
                  {showScheduleState && (
                    <>
                      {headline && <p className={lead}>{headline}</p>}
                      {supporting && <p className={rest}>{supporting}</p>}
                    </>
                  )}
                  {(state === "running" || state === "waiting") &&
                    failureTime &&
                    manualRun && (
                      <p className={rest}>{copy.failedAt(when(failureTime))}</p>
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
        {answer && (
          <section
            data-theme-part="card"
            className="border-input bg-card space-y-2 rounded-xl border p-3 wrap-anywhere"
          >
            <div className="text-muted-foreground flex flex-wrap justify-between gap-x-3 text-sm">
              <h3 className="font-semibold">
                {assignmentPagesTranslations(locale).reports(t.pages.appName)}
              </h3>
              <time dateTime={answer.finished_at ?? undefined}>
                {dayText(answer.finished_at ?? answer.scheduled_for, locale)}
              </time>
            </div>
            <p>{answer.summary}</p>
            <Button
              variant="outline"
              className="h-auto max-w-full shrink text-center whitespace-normal"
              asChild
            >
              <Link
                ref={arranged?.focusOpen}
                href={pathOfThread(answer.thread_id!)}
              >
                {copy.openConversation}
              </Link>
            </Button>
          </section>
        )}
        {inOrder(
          !!arranged,
          <TheTask key="task" card={!!arranged}>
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
            {arranged && task.done_when && (
              <section className="space-y-2 text-sm">
                <h3 className="text-base font-semibold">
                  {assignmentPagesTranslations(locale).doneWhen}
                </h3>
                <p className="wrap-anywhere whitespace-pre-wrap">
                  {task.done_when}
                </p>
              </section>
            )}
            <section className="space-y-2 text-sm">
              <h3 className="text-base font-semibold">{copy.when}</h3>
              <p className="wrap-anywhere">
                {describeTaskSchedule(task, locale, copy.schedule, when)}
              </p>
              <p className="text-muted-foreground">{copy.inZone(place)}</p>
              {monthDay && monthDay > 28 && (
                <p>{copy.shortestMonth(monthDay)}</p>
              )}
              {task.max_runs && (
                <p>
                  {state === "finished" &&
                  (task.automatic_runs_used ?? 0) >= task.max_runs
                    ? copy.allRunsUsed(task.max_runs)
                    : copy.stopsAfter(
                        task.max_runs,
                        task.automatic_runs_used ?? 0,
                      )}
                </p>
              )}
              {task.end_at && <p>{copy.stopsOn(day(task.end_at))}</p>}
              {task.stop_condition && (
                <p className="wrap-anywhere">
                  {copy.stopsWhen(task.stop_condition)}
                </p>
              )}
              {task.goal_objective && (
                <p className="wrap-anywhere">
                  {copy.goal(task.goal_objective)}
                </p>
              )}
              {bounds && <p>{copy.conversationBounds(t.pages.appName)}</p>}
            </section>
            <section className="space-y-2 text-sm">
              <h3 className="text-base font-semibold">{copy.where}</h3>
              {task.context_mode === "fresh_thread_per_run" ? (
                <p>
                  {arranged
                    ? taskPageTranslations(locale).freshEach
                    : copy.fresh}
                </p>
              ) : task.thread_id && titleFailed ? (
                <div>
                  <p>{copy.nameFailed}</p>
                  <Link
                    className="control-target inline-flex items-center underline"
                    href={pathOfThread(task.thread_id)}
                  >
                    {copy.openConversation}
                  </Link>
                </div>
              ) : task.thread_id &&
                conversationTitle === undefined ? null : task.thread_id &&
                conversationTitle !== null ? (
                <p className="wrap-anywhere">
                  {copy.reuseBefore}
                  <Link
                    className="control-target inline-flex min-h-11 items-center underline"
                    href={pathOfThread(task.thread_id)}
                  >
                    {conversationTitle === ""
                      ? copy.openConversation
                      : conversationTitle}
                  </Link>
                  {copy.reuseAfter}
                </p>
              ) : (
                <p>{copy.reuseGone}</p>
              )}
            </section>
          </TheTask>,
          <section
            key="runs"
            className="space-y-2"
            data-testid="scheduled-task-runs"
            hidden={noneBefore}
          >
            <h3 ref={historyHeading} tabIndex={-1} className="font-semibold">
              {arranged ? taskPageTranslations(locale).earlier : copy.history}
            </h3>
            {historyPending ? (
              <p role="status">{t.common.loading}</p>
            ) : retryHistory ? (
              <div>
                <p role="alert">{copy.historyFailed}</p>
                <Button
                  variant="outline"
                  onClick={() => {
                    historyHeading.current?.focus({ preventScroll: true });
                    retryHistory();
                  }}
                >
                  {copy.retry}
                </Button>
              </div>
            ) : (
              !hasRun && (
                <p className="text-muted-foreground text-sm">
                  {copy.hasNotRun}
                </p>
              )
            )}
            <ul
              className={cn(
                "divide-y",
                !!before.length && arranged && "border-y",
              )}
              data-testid="scheduled-task-run-list"
            >
              {before.map((run) => {
                const label = scheduleSentenceStart(
                  when(run.started_at ?? run.scheduled_for),
                  locale,
                );
                const reason = explainFailure(
                  run.error,
                  copy,
                  t,
                  provider,
                  locale,
                );
                const interruptedGoalRun =
                  run.status === "unmet" && reason.interrupted;
                const result = interruptedGoalRun
                  ? copy.interruptedGoal
                  : copy.ended[run.status];
                const outcome =
                  run.trigger === "manual"
                    ? result + " " + copy.manual
                    : result;
                const body =
                  run.status === "failed" ||
                  run.status === "interrupted" ||
                  run.status === "skipped" ||
                  interruptedGoalRun
                    ? reason.sentence
                    : run.summary;
                const done = arranged && run.status === "success" && body;
                const partial = reason.interrupted
                  ? interruptedResultText(run.summary)
                  : null;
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
                    <Icon
                      aria-hidden
                      className={cn(
                        "size-4 shrink-0",
                        arranged ? "self-center" : "mt-0.5",
                      )}
                    />
                    <span className="min-w-0 wrap-anywhere">
                      <span
                        className={cn(
                          "block",
                          arranged ? "text-base" : "font-medium",
                        )}
                      >
                        {label}
                      </span>
                      <span
                        className={cn(
                          arranged && "text-muted-foreground",
                          done && "line-clamp-2",
                        )}
                      >
                        {done
                          ? taskPageTranslations(locale).followed(outcome, done)
                          : outcome}
                      </span>
                      {body && !done && (
                        <span
                          id={
                            reason.interrupted ? historyId + run.id : undefined
                          }
                          className={cn(
                            "text-muted-foreground",
                            reason.interrupted ? "block" : "line-clamp-2",
                          )}
                        >
                          {body}
                        </span>
                      )}
                      {partial && partial !== body && (
                        <span className="text-muted-foreground line-clamp-2">
                          {partial}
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
                  "flex py-2 text-sm",
                  arranged ? "min-h-[60px] gap-3 px-1" : "min-h-11 gap-2",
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
                        aria-label={copy.openHistory(label, outcome)}
                        aria-describedby={
                          reason.interrupted ? historyId + run.id : undefined
                        }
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
                {olderFailed ? copy.retry : copy.showOlder}
              </Button>
            )}
            {olderFailed && <p role="alert">{copy.historyFailed}</p>}
          </section>,
        )}
      </div>
      {footer}
    </div>
  );
}
