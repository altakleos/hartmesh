"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeftIcon } from "lucide-react";
import Link from "next/link";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import {
  WorkPanel,
  type AroundWork,
} from "@/components/workspace/instances/work-panel";
import { WorkSources } from "@/components/workspace/instances/work-sources";
import { usePersonName } from "@/components/workspace/person-name";
import { Refusal } from "@/components/workspace/scheduled-task-refusal";
import { useTold, type Page as Shown } from "@/core/acts/told";
import { synthURL } from "@/core/agent-instances/addresses";
import {
  getInstanceLifecycle,
  operationID,
  type InstanceApiError,
} from "@/core/agent-instances/api";
import { dayText } from "@/core/agent-instances/dates";
import { agentBlock, hasCeiling } from "@/core/agent-instances/presentation";
import { getSynth, type SynthDetail } from "@/core/agent-instances/synths";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { formatInterval } from "@/core/scheduled-tasks/presentation";
import { describeTaskSchedule } from "@/core/scheduled-tasks/task-overview";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  actOnTask,
  getSynthTask,
  type SynthTaskDetail,
  type TaskAct,
} from "@/core/synth-tasks/api";
import {
  copyOf,
  fromSuggestion,
  type TaskDraft,
} from "@/core/synth-tasks/form";
import { useOpened } from "@/core/synth-tasks/hooks";
import { isRefused, whyRefused } from "@/core/synth-tasks/refusals";
import { taskBox } from "@/core/tasks/box";
import { useComingTime } from "@/core/tasks/coming-time";
import { taskURL } from "@/core/tasks/state";

import { SynthTaskBox } from "./task-box";
import { TaskEarlier } from "./task-earlier";
import { TaskMenu } from "./task-menu";
import { openness, TaskSwitch } from "./task-open";
import { TaskPiece } from "./task-piece";
import { taskTimeFormat } from "./task-times";

interface Props {
  id: string;
  /** The synth on whose page it was chosen. */
  from?: string;
  view: "history" | "close" | null;
  /** One of its earlier times, to be read by itself. */
  time: string | null;
  openTime: (time: string) => void;
  /** Back to the page itself; `replace` where there was no such time. */
  leaveTime: (replace?: boolean) => void;
  /** Stands there when the person has no such task. */
  missing: ReactNode;
  back: () => void;
  edit: () => void;
  /** With the synth itself: the form may not be able to read who there is. */
  startNew: (start: TaskDraft | StartWords, synth: SynthDetail) => void;
  /** Why nothing is started at a set time now. */
  schedulerNotice: ReactNode;
  canRun: boolean;
  resumeLimit: string | null;
}
export interface StartWords {
  who: string;
  when: "now";
  words: string;
}

/** A synth's task at set times: how it stands, its newest work, and what it says. */
export function SynthTaskPage(props: Props) {
  const { id, missing } = props;
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const { user } = useAuth();
  const person = [user?.id, user?.system_role, user?.permissions];
  const read = { retry: false, staleTime: 0, gcTime: 0 } as const;
  const task = useQuery({
    ...read,
    queryKey: ["synth-tasks", ...person, "page", id],
    queryFn: ({ signal }) => readAccessible(getSynthTask(id, signal)),
    refetchInterval: 5000,
  });
  const synthId = task.data?.synth.id;
  const synth = useQuery({
    ...read,
    queryKey: ["agent-instances", ...person, synthId, "task-page"],
    enabled: !!synthId,
    queryFn: ({ signal }) => readAccessible(getSynth(synthId!, signal)),
    refetchInterval: 30_000,
  });
  if (task.data === null || synth.data === null) return missing;
  if (task.data && synth.data)
    return (
      <Page
        {...props}
        task={task.data}
        synth={synth.data}
        stale={
          task.isRefetchError || synth.isRefetchError
            ? () => {
                void task.refetch();
                void synth.refetch();
              }
            : null
        }
      />
    );
  const failed = [task, synth].find((query) => query.isLoadingError);
  if (!failed)
    return (
      <p role="status" className="px-4 py-5">
        {t.common.loading}
      </p>
    );
  return (
    <div role="alert" className="grid justify-items-start gap-3 px-4 py-5">
      <p>{copy.loadFailed}</p>
      <Button variant="outline" onClick={() => void failed.refetch()}>
        {copy.retry}
      </Button>
    </div>
  );
}

/** Sends one act at a time, and keeps one whose answer was lost to send the same again. */
function useActs(task: SynthTaskDetail, done: () => void) {
  const client = useQueryClient();
  const capture = useSpaceActionSignal();
  const sending = useRef(false);
  const [busy, setBusy] = useState(false);
  const stands = JSON.stringify([
    task.status,
    task.synth.status,
    task.off,
    task.withdrawn,
    task.state,
    task.work_id,
  ]);
  const told = useTold<
    { act: TaskAct; error?: InstanceApiError; operation: string },
    Shown & { acts: SynthTaskDetail["acts"] }
  >({ of: task.id, stands, acts: task.acts }, { busy });
  const lost = told.said && !told.said.error ? told.said : undefined;
  const said = told.said?.error;
  useEffect(() => {
    if (!said) return;
    return () => {
      // The focus was on it and went with it.
      if (document.activeElement === document.body) done();
    };
  }, [said, done]);
  async function send(job: { act: TaskAct; operation: string }) {
    if (sending.current) return;
    sending.current = true;
    const signal = capture();
    setBusy(true);
    if (said) told.tell(null);
    let failure: unknown;
    try {
      await actOnTask(task.id, job.act, job.operation, signal);
    } catch (error) {
      failure = error;
    }
    if (!signal.aborted) {
      // The page says how it stands now before it says what came of the act.
      await Promise.all(
        ["synth-tasks", "scheduled-tasks", "agent-work", "attention"].map(
          (key) => client.invalidateQueries({ queryKey: [key] }),
        ),
      );
    }
    sending.current = false;
    if (signal.aborted) return;
    const error = isRefused(failure) ? failure : undefined;
    told.tell(
      failure
        ? {
            of: task.id,
            lost: !error,
            wished: ({ acts }) => !acts.includes(job.act),
            said: { ...job, error },
          }
        : null,
    );
    setBusy(false);
    done();
  }
  return {
    busy,
    refused: said,
    lost,
    again: () => void (lost && send(lost)),
    act: (act: TaskAct) => {
      // While one is not confirmed, only that one goes out.
      if (!lost) void send({ act, operation: operationID() });
    },
  };
}

function Page({
  task,
  synth,
  stale,
  from,
  view: viewed,
  time,
  openTime,
  leaveTime,
  back,
  edit,
  startNew,
  schedulerNotice,
  canRun,
  resumeLimit,
}: Props & {
  task: SynthTaskDetail;
  synth: SynthDetail;
  stale: (() => void) | null;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const pages = assignmentPagesTranslations(locale);
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const branding = useBranding();
  const agents = useAgentInstances();
  const reader = useRefusalReader(synth);
  const giver = usePersonName(task.given_by ?? "", true);
  const opens = openness(task, locale, !!stale);
  const mine = task.synth.owner_id === user?.id;
  const { when, place } = taskTimeFormat(task, locale, copy);
  const coming = useComingTime();
  // While an earlier time is read, the page waits behind it with what was typed on it.
  const [met, setMet] = useState(!time);
  if (!time && !met) setMet(true);
  const view = time ? null : viewed;
  const scroll = useRef<HTMLDivElement>(null);
  const lastTime = useRef<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const status = useRef<HTMLDivElement>(null);
  const notice = useRef<HTMLDivElement>(null);
  const href = taskURL(task.id, from);

  const lifecycle = useQuery({
    queryKey: ["agent-instances", user?.id, synth.id, "task-page-operations"],
    enabled: mine,
    queryFn: ({ signal }) => getInstanceLifecycle(synth.id, signal),
    refetchInterval: 5000,
    retry: false,
    gcTime: 0,
  });
  const operations = lifecycle.data?.operations ?? [];

  // Newer work takes the place of what is read here, but not of what is being typed.
  const [shown, setShown] = useState(task.work_id);
  // What belongs to it besides stands below the task, so that the earlier times follow its result.
  const [besides, setBesides] = useState<HTMLElement | null>(null);
  const newer = shown !== task.work_id;
  const show = useCallback(() => setShown(task.work_id), [task.work_id]);
  useLayoutEffect(() => {
    // Some of it is typed in a window, which stands elsewhere in the document.
    const typed = [...document.querySelectorAll("textarea")].some(({ value }) =>
      value.trim(),
    );
    if (newer && !typed) show();
  });

  // A question waits until it is answered, not until it is seen.
  useOpened(
    mine && !time && !view && !newer && task.state !== "question"
      ? { task: task.id }
      : undefined,
    task.key,
  );

  const focusAfter = useCallback(
    () =>
      requestAnimationFrame(() =>
        (notice.current ?? status.current ?? heading.current)?.focus(),
      ),
    [],
  );
  const acts = useActs(task, focusAfter);
  useLayoutEffect(() => {
    if (view) return;
    if (time) {
      if (scroll.current) scroll.current.scrollTop = 0;
      lastTime.current = time;
      return;
    }
    const row =
      lastTime.current &&
      scroll.current?.querySelector<HTMLElement>(
        `[data-time="${CSS.escape(lastTime.current)}"]`,
      );
    lastTime.current = null;
    if (row) row.focus();
    else heading.current?.focus({ preventScroll: true });
  }, [view, time]);

  const repeats = task.schedule_type !== "once";
  const goesOn = task.status === "enabled" && !task.off && !task.withdrawn;
  // What stands above the task names no time that has passed.
  const timed = { ...task, next_run_at: coming(task.next_run_at) };
  const next =
    goesOn && !task.next_blocked && timed.next_run_at
      ? page.runsAgain(when(timed.next_run_at))
      : undefined;
  const { state, last } = task;
  const itself = last?.state === state ? last : null;
  const began = itself?.at ?? task.piece?.attempt?.started_at;
  const ended: AroundWork["ended"] =
    !newer &&
    began &&
    (state === "error" ||
      state === "time_limit" ||
      state === "no_report" ||
      state === "paused")
      ? {
          state,
          lead: page.didNotFinish(when(began)),
          limit: formatInterval(itself?.limit_seconds, locale),
          again: next,
        }
      : null;

  const said = taskBox(task);
  // These would hold nothing but the time, once that has passed.
  const onlyTime =
    !timed.next_run_at &&
    (said?.kind === "first" || (said?.kind === "next" && !said.last));
  const operatorHold = synth.execution?.reason === "operator-hold";
  const box =
    operatorHold && goesOn && said?.kind !== "synthPaused"
      ? ({ kind: "held" } as const)
      : // Nothing that would run next runs without the scheduler.
        schedulerNotice &&
          ["next", "first", "holding", "notAllowed"].includes(said?.kind ?? "")
        ? null
        : onlyTime
          ? null
          : said;
  const can = (act: TaskAct) => task.acts.includes(act);
  const runNow = can("run") && canRun && (
    <Button
      variant={box?.kind === "didNotStart" ? "default" : "outline"}
      disabled={acts.busy}
      onClick={() => acts.act("run")}
    >
      {copy.runNow}
    </Button>
  );
  const buttons = !box
    ? null
    : box.kind === "off" || box.kind === "paused"
      ? can("resume") && (
          <>
            <Button
              disabled={acts.busy || !!resumeLimit}
              aria-label={page.resumeTimes}
              aria-describedby={resumeLimit ? "task-resume-limit" : undefined}
              onClick={() => acts.act("resume")}
            >
              {t.scheduledTasks.actions.resume}
            </Button>
            {resumeLimit && (
              <p id="task-resume-limit" className="w-full text-sm">
                {resumeLimit}
              </p>
            )}
          </>
        )
      : box.kind === "synthPaused"
        ? mine && (
            <Button variant="outline" asChild>
              <Link href={synthURL(synth.id, { tab: "settings" })}>
                {pages.settings}
              </Link>
            </Button>
          )
        : box.kind === "didNotStart"
          ? mine && (
              <>
                {runNow}
                {box.once && (
                  <Button variant="outline" onClick={edit}>
                    {copy.scheduleAgain}
                  </Button>
                )}
              </>
            )
          : box.kind === "first"
            ? runNow
            : null;

  const why =
    acts.refused &&
    whyRefused(acts.refused, t, taskFormTranslations(locale), reader, false);
  const problem = acts.lost ? (
    <div
      ref={notice}
      tabIndex={-1}
      role="alert"
      className="bg-bad-bg space-y-2 rounded-xl p-4"
    >
      <p>{pages.commandUnconfirmed}</p>
      <Button variant="outline" disabled={acts.busy} onClick={acts.again}>
        {pages.retry}
      </Button>
    </div>
  ) : why?.schedule ? (
    <Refusal
      noticeRef={notice}
      error={why.schedule}
      provider={
        administrator ? (branding.providerName ?? undefined) : undefined
      }
      administrator={administrator}
      retry={() => acts.act("run")}
    />
  ) : (
    why && (
      <p
        ref={notice}
        tabIndex={-1}
        role="alert"
        className="bg-bad-bg rounded-xl p-4"
      >
        {why.text}
      </p>
    )
  );

  return (
    <div
      data-testid="synth-task-page"
      className="mx-auto flex h-full min-h-0 w-full max-w-2xl flex-col"
    >
      <div
        ref={scroll}
        data-synth-detail-scroll
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-5"
      >
        {time && (
          <div className="space-y-4">
            <TaskPiece
              key={time}
              task={task}
              synth={synth}
              time={time}
              from={from}
              history={viewed === "history"}
              canRead={hasCeiling(user?.permissions, "agents:read")}
              back={back}
              showTask={leaveTime}
              leave={() => leaveTime(true)}
            />
          </div>
        )}
        {met && (
          <div hidden={!!time} className="space-y-4">
            {view ? (
              <Button
                variant="ghost"
                className="hidden @min-[30rem]/tasks:min-[1024px]:inline-flex"
                onClick={back}
              >
                <ChevronLeftIcon aria-hidden />
                <span className="truncate">{task.name}</span>
              </Button>
            ) : (
              <>
                <div>
                  <h2
                    ref={heading}
                    tabIndex={-1}
                    className="text-xl font-semibold wrap-anywhere outline-none"
                  >
                    {task.name}
                  </h2>
                  <p className="text-muted-foreground mt-1.5 text-sm wrap-anywhere">
                    <Link className="underline" href={synthURL(synth.id)}>
                      {synth.name}
                    </Link>
                    {opens && ` · ${opens}`}
                    {` · ${pages.given(giver ?? "…", dayText(task.given_at, locale))}`}
                  </p>
                </div>
                {schedulerNotice}
                {problem}
                {box && (
                  <SynthTaskBox
                    task={timed}
                    box={box}
                    reader={reader}
                    held={
                      branding.providerLabel
                        ? pages.heldBy(branding.providerLabel)
                        : pages.held
                    }
                    focus={status}
                  >
                    {buttons && (
                      <div className="flex flex-wrap gap-2 max-[767px]:[&>*]:grow">
                        {buttons}
                      </div>
                    )}
                  </SynthTaskBox>
                )}
              </>
            )}
            {stale && <AssignmentRefresh retry={stale} />}
            {newer && shown && !view && (
              <div role="status" className="bg-accent space-y-2 rounded-xl p-4">
                <p>{page.newer(synth.name)}</p>
                <Button variant="outline" onClick={show}>
                  {page.showNewest}
                </Button>
              </div>
            )}
            {shown && (
              <div>
                <WorkPanel
                  key={shown}
                  attention={{
                    href,
                    task: {
                      ended,
                      repeats,
                      besides,
                      withdrawn: !!task.withdrawn,
                      edit,
                      suggest: (words, work) =>
                        startNew(
                          {
                            who: synth.id,
                            when: "now",
                            words,
                            from: fromSuggestion(work, words),
                          },
                          synth,
                        ),
                    },
                  }}
                  instance={synth}
                  unavailable={agentBlock(synth, agents)}
                  canRead={hasCeiling(user?.permissions, "agents:read")}
                  canWrite={hasCeiling(user?.permissions, "agents:write")}
                  canActivate={
                    // The work itself says who has it in hand.
                    (mine || task.mine !== undefined) &&
                    hasCeiling(user?.permissions, "runs:create")
                  }
                  canStop={hasCeiling(user?.permissions, "runs:cancel")}
                  initialWork={shown}
                  view={view}
                  lifecycleOperations={operations}
                  lifecyclePending={operations.some(
                    ({ complete }) => !complete,
                  )}
                />
              </div>
            )}
            {!view && <TaskEarlier task={task} open={openTime} />}
            {!view && (
              <section
                data-theme-part="card"
                className="border-border bg-card space-y-4 rounded-xl border p-4 wrap-anywhere [&_h4]:text-sm [&_h4]:font-medium"
              >
                <h3 className="font-semibold">{page.theTask}</h3>
                <p className="whitespace-pre-wrap">{task.objective}</p>
                {task.success_criteria && (
                  <div>
                    <h4>{pages.doneWhen}</h4>
                    <p className="whitespace-pre-wrap">
                      {task.success_criteria}
                    </p>
                  </div>
                )}
                {task.sources.length > 0 && (
                  <div className="space-y-2">
                    <h4>{pages.filesToUse}</h4>
                    <WorkSources
                      sources={task.sources}
                      instance={synth}
                      reader={reader}
                    />
                  </div>
                )}
                {task.responsibility && (
                  <div>
                    <h4>{t.agentWork.responsibility}</h4>
                    <p>{task.responsibility}</p>
                  </div>
                )}
                <div>
                  <h4>{copy.when}</h4>
                  <p>
                    {describeTaskSchedule(task, locale, copy.schedule, when)}
                  </p>
                  <p className="text-muted-foreground text-sm">
                    {copy.inZone(place)}
                  </p>
                </div>
                {!repeats && task.review_required && (mine || reader.owner) && (
                  <div>
                    <h4>{pages.reviewLabel}</h4>
                    <p>
                      {mine ? pages.review : pages.ownerReviews(reader.owner!)}
                    </p>
                  </div>
                )}
                <TaskSwitch
                  target={{ task: task.id }}
                  synth={synth}
                  task={task}
                  stale={!!stale}
                />
              </section>
            )}
            {!view && (
              <div ref={setBesides} className="space-y-4 empty:hidden" />
            )}
          </div>
        )}
      </div>
      {!view && !time && (
        <TaskMenu
          task={task}
          busy={acts.busy || !!acts.lost}
          canRun={canRun}
          resumeLimit={resumeLimit}
          act={acts.act}
          edit={edit}
          copy={() => startNew(copyOf({ kind: "timed", task }), synth)}
        />
      )}
    </div>
  );
}
