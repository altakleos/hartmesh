"use client";

import { useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { ClockIcon, Square, UsersIcon } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import { TaskRow } from "@/components/workspace/tasks/task-row";
import { InstanceApiError, operationID } from "@/core/agent-instances/api";
import { dayText } from "@/core/agent-instances/dates";
import type { Locale } from "@/core/i18n";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { sentenceSubject } from "@/core/i18n/sentence-subject";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  stopOthersTask,
  type OthersPage,
  type OthersStop,
  type OthersTask,
} from "@/core/synth-tasks/api";
import { cn } from "@/lib/utils";

import { NARROW_BUTTON } from "./narrow-button";
import { StopDialog } from "./stop-dialog";

function useGiver(id: string | null) {
  const { t } = useI18n();
  const inline = usePersonName(id ?? "", true);
  const first = usePersonName(id ?? "", "sentence");
  return id
    ? { inline: inline ?? "…", first: first ?? "…" }
    : {
        inline: t.people.unknown,
        first: sentenceSubject(null, t.people.unknown),
      };
}

/** What it is called for the synth's owner, who may not read its words. */
export function useOthersTitle(task: OthersTask | undefined) {
  const { locale } = useI18n();
  const { first } = useGiver(task?.giver_id ?? null);
  return task && taskListsTranslations(locale).others.task(first);
}

function stands(task: OthersTask, giver: string, locale: Locale) {
  const copy = taskListsTranslations(locale).others;
  const day = dayText(task.at ?? "", locale);
  switch (task.state) {
    case "working":
      return copy.workingSince(
        task.at
          ? new Date(task.at).toLocaleTimeString(locale, { timeStyle: "short" })
          : "…",
      );
    case "stopping":
      return assignmentPagesTranslations(locale).row.stopping;
    case "starting":
    case "not-started":
      return copy.waitingToStart;
    case "waiting":
      return copy.waitingFor(giver, day);
    case "did-not-finish":
      return copy.didNotFinish(task.at && day);
    case "not-resumed":
      return copy.notResumed(day);
  }
}

export function OthersTaskRow({
  task,
  current,
  select,
}: {
  task: OthersTask;
  current: boolean;
  select: (id: string) => void;
}) {
  const { locale } = useI18n();
  const { inline } = useGiver(task.giver_id);
  return (
    <TaskRow
      title={useOthersTitle(task)!}
      icon={UsersIcon}
      tone="quiet"
      status={stands(task, inline, locale)}
      selected={current}
      data-assignment-row={task.id}
      onClick={() => select(task.id)}
    />
  );
}

/** A stop takes a moment. After this time it may be stuck. */
const STUCK = 15_000;

/** Whether the stop of this work has been under way for long, as far as this page knows. */
function useLate(attempt: string | null) {
  const [late, setLate] = useState<string | null>(null);
  useEffect(() => {
    if (!attempt) return;
    const timer = setTimeout(() => setLate(attempt), STUCK);
    return () => clearTimeout(timer);
  }, [attempt]);
  return attempt !== null && late === attempt;
}

/** Somebody else's closed task beneath its title: that it is there, how it stands, and Stop. */
export function OthersTaskDetail({
  instance,
  task,
  listed,
  canStop,
  queryKey,
  changed,
}: {
  instance: { id: string; name: string };
  task: OthersTask;
  /** False once it went from the list, so that only its giver knows how it stands. */
  listed: boolean;
  canStop: boolean;
  /** Of the list it is in. */
  queryKey: unknown[];
  /** Reads the list and the task again. */
  changed: () => void;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const texts = taskListsTranslations(locale).others;
  const { inline: giver } = useGiver(task.giver_id);
  const client = useQueryClient();
  const capture = useSpaceActionSignal();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{
    text: string;
    /** The work whose stop it speaks of. */
    attempt: string;
    about: "failed" | "ended" | "newer";
  } | null>(null);
  // Names the work that was shown when Stop was pressed. Kept until the server
  // answered, so that asking again about the same work is the same request.
  const request = useRef<OthersStop>(undefined);
  const button = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);

  const stopping = task.state === "stopping";
  const late = useLate(stopping ? task.attempt : null);
  // A stop can be written down and never reach the work. Then it is sent again.
  const stoppable =
    listed &&
    canStop &&
    !!task.attempt &&
    (!stopping ||
      late ||
      (notice?.about === "failed" && notice.attempt === task.attempt));
  // It goes with the work it speaks of, and does not come back.
  if (notice && !busy) {
    const replaced = !!task.attempt && notice.attempt !== task.attempt;
    if (notice.about === "failed" && listed && replaced)
      setNotice({
        text: texts.newerWork(instance.name),
        attempt: notice.attempt,
        about: "newer",
      });
    else if (
      notice.about === "ended" ? listed && replaced : !listed || !task.attempt
    )
      setNotice(null);
  }
  const offered = useRef(stoppable);
  useLayoutEffect(() => {
    // Stop had the focus and went with it.
    if (
      offered.current &&
      !stoppable &&
      document.activeElement === document.body
    )
      box.current?.focus({ preventScroll: true });
    offered.current = stoppable;
  }, [stoppable]);

  function ask() {
    if (task.attempt && request.current?.attempt !== task.attempt)
      request.current = { operation_id: operationID(), attempt: task.attempt };
    setAsking(true);
  }
  async function stop() {
    if (!request.current) return;
    const { attempt } = request.current;
    const signal = capture();
    setBusy(true);
    setNotice(null);
    try {
      const stopped = await stopOthersTask(
        instance.id,
        task.id,
        request.current,
        signal,
      );
      request.current = undefined;
      await client.cancelQueries({ queryKey });
      client.setQueryData<InfiniteData<OthersPage>>(
        queryKey,
        (data) =>
          data && {
            ...data,
            pages: data.pages.map((page) => ({
              ...page,
              tasks: page.tasks.map((one) =>
                one.id === task.id ? stopped : one,
              ),
            })),
          },
      );
    } catch (error) {
      if (signal.aborted) return;
      if (!(error instanceof InstanceApiError) || error.status >= 500) {
        setNotice({ text: copy.stopFailed, attempt, about: "failed" });
        return;
      }
      request.current = undefined;
      if (error.reason === "newer-work")
        setNotice({
          text: texts.newerWork(instance.name),
          attempt,
          about: "newer",
        });
      else if (error.status === 404 || error.reason === "already-ended")
        setNotice({
          text: copy.stopNothing(instance.name),
          attempt,
          about: "ended",
        });
      // Opened by its giver meanwhile, its own page comes here.
      else if (error.reason !== "task-open")
        setNotice({
          text: t.agentInstances.operationError,
          attempt,
          about: "failed",
        });
    } finally {
      if (!signal.aborted) {
        setBusy(false);
        setAsking(false);
        changed();
      }
    }
  }

  return (
    <div className="@container space-y-3">
      <p className="text-muted-foreground -mt-2 text-sm wrap-anywhere">
        {instance.name} · {texts.given(dayText(task.given_at, locale))}
      </p>
      <div className="bg-accent relative space-y-3 rounded-xl p-4 pl-11 wrap-anywhere @max-[13rem]:px-2">
        <ClockIcon
          aria-hidden
          className="text-primary absolute top-4.5 left-4 size-5 @max-[13rem]:hidden"
        />
        <div
          ref={box}
          role="status"
          tabIndex={-1}
          data-testid="others-task"
          className="space-y-1 outline-none"
        >
          {listed && (
            <p>
              {task.state === "stopping"
                ? copy.stopPending(instance.name)
                : stands(task, giver, locale) +
                  (locale === "zh-CN" ? "。" : ".")}
            </p>
          )}
          <p>
            {listed && ["waiting", "did-not-finish"].includes(task.state)
              ? texts.inAttention(giver)
              : texts.onlyGiver(giver)}
          </p>
        </div>
        {stoppable && (
          <Button
            className={cn("w-full", NARROW_BUTTON)}
            variant="outline"
            disabled={busy}
            ref={button}
            onClick={ask}
          >
            <Square aria-hidden />
            {copy.stop}
          </Button>
        )}
        {notice && <p role="status">{notice.text}</p>}
      </div>
      <StopDialog
        open={asking}
        text={texts.stopDescription(instance.name, giver)}
        busy={busy}
        close={() => setAsking(false)}
        stop={() => void stop()}
        focusAfter={() => button.current ?? box.current}
      />
    </div>
  );
}
