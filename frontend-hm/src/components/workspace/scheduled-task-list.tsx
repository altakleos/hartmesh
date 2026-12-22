"use client";

import {
  CheckIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  ClockIcon,
  PauseIcon,
  PlayIcon,
} from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";
import {
  scheduledTaskOverviewTranslations,
  type ScheduledTaskOverviewCopy,
} from "@/core/i18n/locales/scheduled-task-overview";
import {
  describeTaskSchedule,
  scheduleDay,
  scheduleClock,
  taskGroups,
  taskOverview,
  zonePlace,
} from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import { cn } from "@/lib/utils";

function cap(value: string, locale: string) {
  return value.charAt(0).toLocaleUpperCase(locale) + value.slice(1);
}

export function taskTimeFormat(
  task: Pick<ScheduledTask, "timezone">,
  locale: string,
  copy: ScheduledTaskOverviewCopy,
) {
  const deviceZone = new Intl.DateTimeFormat().resolvedOptions().timeZone;
  let zone = task.timezone || "UTC";
  let canonical = zone;
  try {
    canonical = new Intl.DateTimeFormat(locale, {
      timeZone: zone,
    }).resolvedOptions().timeZone;
  } catch {
    zone = canonical = "UTC";
  }
  const city = zonePlace(zone);
  const place = city.hasCity ? copy.zone(city.name) : city.name;
  const different = canonical !== deviceZone;
  const relative = (difference: -1 | 0 | 1) =>
    [copy.yesterday, copy.today, copy.tomorrow][difference + 1]!;
  const day = (value: string) => scheduleDay(value, locale, zone, relative);
  const localClock = (value: string) => scheduleClock(value, locale, zone);
  const withZone = (value: string) =>
    different ? copy.besideZone(value, place) : value;
  const clock = (value: string) => withZone(localClock(value));
  const when = (value: string) =>
    withZone(copy.dayAndTime(day(value), localClock(value)));
  return { day, clock, when, place };
}

export function ScheduledTaskList({
  tasks,
  selected,
  selectedOverview,
  schedulerRunning,
  quota,
  onOpen,
}: {
  tasks: ScheduledTask[];
  selected: string | null;
  selectedOverview?: ReturnType<typeof taskOverview>;
  schedulerRunning: boolean;
  quota: { count: number; limit: number } | null;
  onOpen: (task: ScheduledTask, element: HTMLButtonElement) => void;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const grouped = taskGroups(tasks);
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
                const { state, review } =
                  task.id === selected && selectedOverview
                    ? selectedOverview
                    : taskOverview(task, []);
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
                const Icon = caution
                  ? CircleAlertIcon
                  : state === "running"
                    ? PlayIcon
                    : group === "paused"
                      ? PauseIcon
                      : group === "finished"
                        ? CheckIcon
                        : ClockIcon;
                const next =
                  schedulerRunning && task.next_run_at
                    ? copy.next(times.when(task.next_run_at))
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
                  finished: review
                    ? copy.failedDay(day)
                    : copy.finishedDay(day),
                  failedOnce: copy.failedDay(day),
                  didNotRun: copy.didNotRunDay(day),
                }[state].trim();
                return (
                  <li key={task.id}>
                    <button
                      type="button"
                      ref={(node) => {
                        if (node) buttons.current.set(task.id, node);
                        else buttons.current.delete(task.id);
                      }}
                      data-testid={`scheduled-task-item-${task.id}`}
                      aria-current={selected === task.id ? "true" : undefined}
                      onClick={(event) => onOpen(task, event.currentTarget)}
                      className={cn(
                        "hover:bg-muted/50 flex min-h-[60px] w-full items-center gap-3 border-l-[3px] border-transparent py-3 pr-2 pl-1.5 text-left",
                        selected === task.id && "border-primary bg-surface",
                      )}
                    >
                      <span
                        data-theme-part="tile"
                        aria-hidden
                        className={cn(
                          "grid size-9 shrink-0 place-items-center rounded-lg",
                          caution
                            ? "bg-bad-bg text-bad"
                            : group === "paused"
                              ? "bg-muted text-muted-foreground"
                              : "bg-accent text-primary",
                        )}
                      >
                        <Icon className="size-5" />
                      </span>
                      <span className="min-w-0 flex-1 wrap-anywhere">
                        <span className="block font-semibold">
                          {task.title}
                        </span>
                        <span className="text-muted-foreground block text-sm">
                          {describeTaskSchedule(
                            task,
                            locale,
                            copy.schedule,
                            times.when,
                            true,
                          )}
                        </span>
                        <span
                          className={cn(
                            "block text-sm",
                            caution ? "text-bad" : "text-muted-foreground",
                          )}
                        >
                          {status}
                        </span>
                        {(state === "repeatFailure" ||
                          (state === "next" && review)) && (
                          <span className="text-muted-foreground block text-sm">
                            {next}
                          </span>
                        )}
                      </span>
                      <ChevronRightIcon
                        aria-hidden
                        className="text-muted-foreground size-4 shrink-0"
                      />
                    </button>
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

export const scheduleSentenceStart = cap;
