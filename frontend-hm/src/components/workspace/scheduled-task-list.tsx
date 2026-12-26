"use client";

import {
  CheckIcon,
  CircleAlertIcon,
  ClockIcon,
  PauseIcon,
  PlayIcon,
} from "lucide-react";
import { useLayoutEffect, useRef, useState, type ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import {
  nextOf,
  SynthTaskRow,
  TaskRow,
  whoAndWhen,
} from "@/components/workspace/tasks/task-row";
import { taskTimeFormat } from "@/components/workspace/tasks/task-times";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import {
  describeTaskSchedule,
  taskGroups,
  taskOverview,
} from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import {
  isSynthTask,
  type AnyTask,
  type SynthTask,
} from "@/core/synth-tasks/api";
import { useComingTime } from "@/core/tasks/coming-time";
import { groupScheduled } from "@/core/tasks/state";

export { taskTimeFormat };

function cap(value: string, locale: string) {
  return value.charAt(0).toLocaleUpperCase(locale) + value.slice(1);
}

export function ScheduledTaskList({
  tasks,
  synthTasks,
  selected,
  selectedOverview,
  schedulerRunning,
  quota,
  onOpen,
  onOpenSynthTask,
}: {
  tasks: ScheduledTask[];
  /** Those of the person's synths, among which each row says who does it. */
  synthTasks?: SynthTask[];
  selected: string | null;
  selectedOverview?: ReturnType<typeof taskOverview>;
  schedulerRunning: boolean;
  quota: { count: number; limit: number } | null;
  onOpen: (task: ScheduledTask, element: HTMLButtonElement) => void;
  onOpenSynthTask?: (task: SynthTask, element: HTMLButtonElement) => void;
}) {
  const { locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const grouped: Record<"active" | "paused" | "finished", AnyTask[]> =
    synthTasks ? groupScheduled([...tasks, ...synthTasks]) : taskGroups(tasks);
  const [finishedCount, setFinishedCount] = useState(5);
  const awaiting = useRef<string | null>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());

  useLayoutEffect(() => {
    if (!awaiting.current) return;
    buttons.current.get(awaiting.current)?.focus();
    awaiting.current = null;
  }, [finishedCount]);

  return (
    <div className="flex flex-col gap-5" data-testid="scheduled-task-list">
      {(["active", "paused", "finished"] as const).map((group) => {
        const rows = grouped[group];
        if (!rows.length) return null;
        const shown =
          group === "finished" ? rows.slice(0, finishedCount) : rows;
        return (
          <section key={group} aria-label={copy[group]}>
            <div className="flex items-center justify-between gap-3 py-2">
              <h2 className="font-semibold">{copy[group]}</h2>
              {group === "active" && quota && (
                <p className="text-muted-foreground text-sm">
                  {copy.count(quota.count, quota.limit)}
                </p>
              )}
            </div>
            <ul className="divide-y border-y">
              {shown.map((task) => {
                const row = {
                  ref: (node: HTMLButtonElement | null) => {
                    if (node) buttons.current.set(task.id, node);
                    else buttons.current.delete(task.id);
                  },
                  "data-testid": `scheduled-task-item-${task.id}`,
                  selected: selected === task.id,
                };
                return (
                  <li key={task.id}>
                    {isSynthTask(task) ? (
                      <SynthTaskRow
                        task={task}
                        mine
                        owner={null}
                        named
                        schedulerRunning={schedulerRunning}
                        open={(element) => onOpenSynthTask?.(task, element)}
                        {...row}
                      />
                    ) : (
                      <OwnTaskRow
                        task={task}
                        group={group}
                        named={!!synthTasks}
                        overview={
                          task.id === selected && selectedOverview
                            ? selectedOverview
                            : taskOverview(task, [])
                        }
                        schedulerRunning={schedulerRunning}
                        onClick={(event) => onOpen(task, event.currentTarget)}
                        {...row}
                      />
                    )}
                  </li>
                );
              })}
            </ul>
            {group === "finished" && finishedCount < rows.length && (
              <Button
                className="mt-2"
                variant="outline"
                onClick={() => {
                  awaiting.current = rows[finishedCount]?.id ?? null;
                  setFinishedCount(finishedCount + 20);
                }}
              >
                {copy.showMore(20)}
              </Button>
            )}
          </section>
        );
      })}
    </div>
  );
}

function OwnTaskRow({
  task,
  group,
  named,
  overview: { state, review },
  schedulerRunning,
  ...row
}: {
  task: ScheduledTask;
  group: "active" | "paused" | "finished";
  named: boolean;
  overview: ReturnType<typeof taskOverview>;
  schedulerRunning: boolean;
} & Omit<
  ComponentProps<typeof TaskRow>,
  "title" | "line" | "icon" | "tone" | "status" | "beneath"
>) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const times = taskTimeFormat(task, locale, copy);
  const last = review?.time ?? task.last_run_at;
  const day = last ? times.day(last) : "";
  const caution =
    review !== null ||
    state === "repeatFailure" ||
    state === "failedOnce" ||
    state === "didNotRun" ||
    state === "goalPause" ||
    state === "schedulePause";
  const icon = caution
    ? CircleAlertIcon
    : state === "running"
      ? PlayIcon
      : group === "paused"
        ? PauseIcon
        : group === "finished"
          ? CheckIcon
          : ClockIcon;
  const coming = useComingTime();
  const at = coming(task.next_run_at);
  const next = named
    ? nextOf(task, locale, copy, coming, schedulerRunning)
    : schedulerRunning && task.next_run_at
      ? at
        ? copy.next(times.when(at))
        : ""
      : copy.notRunning;
  const status = {
    next: review ? copy.repeatFailure : next,
    repeatFailure: copy.repeatFailure,
    running: copy.running,
    waiting: copy.waiting,
    paused: copy.paused,
    stoppedItself: copy.stoppedItself,
    goalPause: copy.autoPaused(t.pages.appName),
    schedulePause: copy.autoPaused(t.pages.appName),
    done: review ? copy.failedDay(day) : copy.doneDay(day),
    finished: review ? copy.failedDay(day) : copy.finishedDay(day),
    failedOnce: copy.failedDay(day),
    didNotRun: copy.didNotRunDay(day),
  }[state].trim();
  return (
    <TaskRow
      title={task.title}
      line={whoAndWhen(
        named && t.pages.appName,
        describeTaskSchedule(task, locale, copy.schedule, times.when, true),
        locale,
      )}
      icon={icon}
      tone={caution ? "bad" : group === "paused" ? "quiet" : "plain"}
      status={status}
      beneath={
        state === "repeatFailure" || (state === "next" && review)
          ? next
          : undefined
      }
      {...row}
    />
  );
}

export const scheduleSentenceStart = cap;
