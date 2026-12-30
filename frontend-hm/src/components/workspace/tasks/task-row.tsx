"use client";

import {
  CheckIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  CircleHelpIcon,
  ClockIcon,
  FileIcon,
  PauseIcon,
  PlayIcon,
  SquareIcon,
  UsersIcon,
  XIcon,
  type LucideIcon,
} from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import {
  scheduledTaskOverviewTranslations,
  type ScheduledTaskOverviewCopy,
} from "@/core/i18n/locales/scheduled-task-overview";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { parseCron } from "@/core/scheduled-tasks/cron";
import { describeTaskSchedule } from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import type { SynthTask } from "@/core/synth-tasks/api";
import { useComingTime } from "@/core/tasks/coming-time";
import { taskStanding } from "@/core/tasks/state";
import { cn } from "@/lib/utils";

import { taskTimeFormat } from "./task-times";

export type RowTone = "plain" | "quiet" | "ask" | "bad";
const TILE: Record<RowTone, string> = {
  plain: "bg-accent text-primary",
  quiet: "bg-muted text-muted-foreground",
  ask: "bg-amber-500/15 text-amber-800 dark:text-amber-300",
  bad: "bg-bad-bg text-bad",
};

/** One task in a list: its name, who does it and when, and how it stands. */
export function TaskRow({
  title,
  line,
  icon: Icon,
  tone,
  status,
  reserveStatus,
  beneath,
  selected = false,
  className,
  ...button
}: {
  title: string;
  line?: ReactNode;
  icon: LucideIcon;
  tone: RowTone;
  status: ReactNode;
  reserveStatus?: string;
  beneath?: string;
  selected?: boolean;
} & Omit<ComponentProps<"button">, "title">) {
  return (
    <button
      type="button"
      aria-current={selected ? "true" : undefined}
      className={cn(
        "hover:bg-muted/50 flex min-h-[60px] w-full items-center gap-3 border-l-[3px] border-transparent py-3 pr-2 pl-1.5 text-left",
        selected && "border-primary bg-surface",
        className,
      )}
      {...button}
    >
      <span
        data-theme-part="tile"
        aria-hidden
        className={cn(
          "grid size-9 shrink-0 place-items-center rounded-lg",
          TILE[tone],
        )}
      >
        <Icon className="size-5" />
      </span>
      <span className="min-w-0 flex-1 wrap-anywhere">
        <span data-line className="block font-semibold">
          {title}
        </span>
        {line && (
          <span data-line className="text-muted-foreground block text-sm">
            {line}
          </span>
        )}
        {!status && reserveStatus && (
          <span
            aria-hidden
            className="invisible block text-sm font-semibold before:content-[attr(data-label)]"
            data-label={reserveStatus}
          />
        )}
        {status && (
          <span
            data-line
            className={cn(
              "block text-sm",
              tone === "bad" ? "text-bad" : "text-muted-foreground",
            )}
          >
            {status}
          </span>
        )}
        {beneath && (
          <span data-line className="text-muted-foreground block text-sm">
            {beneath}
          </span>
        )}
      </span>
      <ChevronRightIcon
        aria-hidden
        className="text-muted-foreground size-4 shrink-0"
      />
    </button>
  );
}

/** What the person who reads it has to know, or to do. */
export function Strong({ children }: { children: ReactNode }) {
  return <strong className="text-foreground font-semibold">{children}</strong>;
}

/** Who does it and when. Beside others the clock goes on in lower case. */
export function whoAndWhen(
  who: ReactNode,
  schedule: string,
  locale: string,
): ReactNode {
  return who ? (
    <>
      {who} · {schedule.charAt(0).toLocaleLowerCase(locale)}
      {schedule.slice(1)}
    </>
  ) : (
    schedule
  );
}

/**
 * When it runs next: the day alone where the line above it says the clock.
 * Empty where the server's time has passed, which says nothing of the scheduler.
 */
export function nextOf(
  task: Pick<
    ScheduledTask,
    "schedule_type" | "schedule_spec" | "timezone" | "next_run_at"
  >,
  locale: string,
  copy: ScheduledTaskOverviewCopy,
  coming: (at: string | null) => string | null,
  schedulerRunning = true,
) {
  if (!schedulerRunning || !task.next_run_at) return copy.notRunning;
  if (!coming(task.next_run_at)) return "";
  const times = taskTimeFormat(task, locale, copy);
  const { cron } = task.schedule_spec;
  const clockIsSaid =
    !times.elsewhere &&
    task.schedule_type === "cron" &&
    typeof cron === "string" &&
    ["daily", "weekly", "monthly"].includes(parseCron(cron).preset);
  return copy.next((clockIsSaid ? times.day : times.when)(task.next_run_at));
}

export function SynthTaskRow({
  task,
  mine,
  owner,
  asked = mine,
  named = false,
  schedulerRunning = true,
  open,
  ...row
}: {
  task: SynthTask;
  /** Whether the reader owns the synth; else its owner's name, null for nobody. */
  mine: boolean;
  owner: string | null;
  /** Whether its question is asked of the reader, too. */
  asked?: boolean;
  /** Among tasks of others it says who does it. */
  named?: boolean;
  schedulerRunning?: boolean;
  open: (element: HTMLButtonElement) => void;
} & Omit<
  ComponentProps<typeof TaskRow>,
  "title" | "line" | "icon" | "tone" | "status" | "beneath" | "onClick"
>) {
  const { locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const pages = assignmentPagesTranslations(locale);
  const texts = taskListsTranslations(locale);
  const times = taskTimeFormat(task, locale, copy);
  const coming = useComingTime();
  const next = nextOf(
    task,
    locale,
    copy,
    coming,
    schedulerRunning && task.next_blocked !== "ceiling",
  );
  const standing = taskStanding(task);
  const day = "at" in standing && standing.at ? times.day(standing.at) : "";
  const waiting =
    owner === null ? pages.waitingForOwner : pages.waitingFor(owner);
  const [icon, tone, status, beneath] = ((): [
    LucideIcon,
    RowTone,
    ReactNode,
    string?,
  ] => {
    switch (standing.kind) {
      case "withdrawn":
        return [XIcon, "quiet", texts.withdrawn(day).trim()];
      case "paused":
        return [PauseIcon, "quiet", copy.paused];
      case "off":
        return [
          PauseIcon,
          mine ? "ask" : "quiet",
          mine
            ? texts.offOwner
            : owner === null
              ? texts.offNobody
              : texts.offReader(owner),
        ];
      case "synthPaused":
        return [PauseIcon, "quiet", texts.synthPaused(task.synth.name)];
      case "working":
        return [PlayIcon, "plain", <Strong key="">{pages.row.working}</Strong>];
      case "waiting":
        return [ClockIcon, "plain", copy.waiting];
      case "question":
        return asked
          ? [
              CircleHelpIcon,
              "ask",
              <Strong key="">{pages.row.question}</Strong>,
            ]
          : [CircleHelpIcon, "quiet", waiting];
      case "answered":
      case "changes":
        return [
          CircleHelpIcon,
          "quiet",
          mine ? pages.row[standing.kind] : waiting,
        ];
      case "review":
        return [
          FileIcon,
          "plain",
          mine ? (
            <Strong key="">{pages.row.review}</Strong>
          ) : owner === null ? (
            waiting
          ) : (
            texts.waitsReview(owner)
          ),
        ];
      case "didNotFinish":
        return [CircleAlertIcon, "bad", copy.repeatFailure, next];
      case "didNotRun":
        return [CircleAlertIcon, "bad", copy.didNotRunDay(day).trim()];
      case "failed":
      case "noResult":
      case "interrupted":
        return [CircleAlertIcon, "bad", pages.row[standing.kind]];
      case "edited":
        return [FileIcon, "quiet", pages.row.edited];
      case "stopped":
        return [SquareIcon, "quiet", pages.row.stopped];
      case "done":
        return [CheckIcon, "quiet", copy.doneDay(day).trim()];
      case "next":
        return [
          ClockIcon,
          "plain",
          standing.newResult ? (
            <>
              <Strong>{texts.newResult}</Strong>
              {next && ` · ${next}`}
            </>
          ) : next ? (
            <span className="grid">
              {/* Reserve the wrapped height of the unread state during refresh. */}
              <span
                aria-hidden
                className="invisible col-start-1 row-start-1 after:content-[attr(data-time)]"
                data-time={` · ${next}`}
              >
                <span
                  className="font-semibold before:content-[attr(data-label)]"
                  data-label={texts.newResult}
                />
              </span>
              <span className="col-start-1 row-start-1">{next}</span>
            </span>
          ) : null,
        ];
    }
  })();
  const who = named && (
    <>
      {task.synth.name}
      {task.open_to_everyone && (
        <>
          {" "}
          <UsersIcon aria-hidden className="inline size-3.5 align-[-0.15em]" />
          <span className="sr-only">{texts.openToEveryone}</span>
        </>
      )}
    </>
  );
  return (
    <TaskRow
      title={task.name}
      line={whoAndWhen(
        who,
        describeTaskSchedule(task, locale, copy.schedule, times.when, true),
        locale,
      )}
      icon={icon}
      tone={tone}
      status={status}
      reserveStatus={standing.kind === "next" ? texts.newResult : undefined}
      beneath={beneath}
      onClick={(event) => open(event.currentTarget)}
      {...row}
    />
  );
}
