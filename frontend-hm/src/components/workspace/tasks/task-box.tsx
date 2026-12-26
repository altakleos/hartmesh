"use client";

import {
  CircleAlertIcon,
  ClockIcon,
  InfoIcon,
  PauseIcon,
  SkipForwardIcon,
} from "lucide-react";
import type { ReactNode, RefObject } from "react";

import { usePersonName } from "@/components/workspace/person-name";
import { dayText } from "@/core/agent-instances/dates";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import type { SynthTaskDetail } from "@/core/synth-tasks/api";
import type { TaskBox } from "@/core/tasks/box";
import { cn } from "@/lib/utils";

import { taskTimeFormat } from "./task-times";

const LOOK = {
  quiet: ["bg-accent", "text-primary"],
  warn: ["bg-warn-bg", "text-warn"],
  bad: ["bg-bad-bg", "text-bad"],
} as const;

/** The box above a synth's task, in one or two sentences. */
export function SynthTaskBox({
  task,
  box,
  reader,
  held,
  focus,
  children,
}: {
  task: SynthTaskDetail;
  box: TaskBox | { kind: "held" };
  reader: RefusalReader;
  /** The sentence of whoever paused all synths. */
  held: string;
  focus: RefObject<HTMLDivElement | null>;
  /** What can be pressed in it. */
  children?: ReactNode;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const { day, when } = taskTimeFormat(task, locale, copy);
  const withdrawer = usePersonName(task.withdrawn?.by ?? "", true);
  const previous = usePersonName(task.off?.previous_owner ?? "", "sentence");
  const { name, isOwner, owner } = reader;
  const next = task.next_run_at ? when(task.next_run_at) : null;
  // It says "again" only where it will.
  const again =
    next && task.status === "enabled" && !task.next_blocked
      ? page.runsAgain(next)
      : null;
  const notAllowed = isOwner
    ? page.notAllowed
    : page.notAllowedOf(owner ?? t.people.unknown);
  const gap = locale === "zh-CN" ? "" : " ";
  const join = (...parts: (string | null | false | undefined)[]) =>
    parts.filter(Boolean).join(gap);

  function waiting(because: "question" | "answered" | "changes" | "working") {
    const { waits } = page;
    const asked = day(
      task.piece?.attempt?.started_at ??
        task.piece?.created_at ??
        task.last?.at ??
        "",
    );
    return {
      question: () =>
        isOwner
          ? [waits.question(name, asked), page.answerBelow]
          : [waits.questionOf(name, owner ?? t.people.unknown, asked)],
      answered: () => [waits.answered(name), page.resumeBelow],
      changes: () => [waits.changes(name), page.resumeBelow],
      working: () => [waits.working(name)],
    }[because]();
  }

  // The server's next time is left out once it has passed; `next` is null then.
  function said(): [string?, string?] {
    switch (box.kind) {
      case "withdrawn":
        return page.withdrawn(
          withdrawer ?? "…",
          task.withdrawn?.at ? dayText(task.withdrawn.at, locale) : "…",
        );
      case "off":
        if (isOwner)
          return previous
            ? page.offHanded(previous, name)
            : page.offOwned(name);
        return owner ? page.offReader(name, owner) : page.offNobody(name);
      case "paused":
        return isOwner || !owner ? [copy.pausedFull] : page.pausedReader(owner);
      case "synthPaused":
        return [
          page.synthPaused(name),
          isOwner
            ? page.resumeSynth(name)
            : owner
              ? page.onlyOwner(owner)
              : undefined,
        ];
      case "held":
        return page.held(held);
      case "waiting":
        return [copy.waitingFull, isOwner ? copy.waitingPause : undefined];
      case "skipped": {
        const [why, below] = waiting(box.because);
        return [
          join(page.skipped(when(box.at)), why),
          join(isOwner && below, next && page.nextTime(next)),
        ];
      }
      case "holding": {
        const [why, below] = waiting(box.because);
        return [why!, join(isOwner && below, next && page.skipsIfOpen(next))];
      }
      case "notAllowed":
        return [next ? page.doesNotRun(when(box.at)) : undefined, notAllowed];
      case "didNotStart": {
        if (box.why === "synth_paused")
          return [page.didNotRun(when(box.at), name), again ?? undefined];
        if (box.why === "waited_too_long")
          return [copy.why.queue_timeout, again ?? undefined];
        const detail = task.last?.detail;
        const why = detail?.file
          ? join(page.fileGone(detail.file, name), isOwner && page.otherFile)
          : detail?.code === "ceiling"
            ? notAllowed
            : synthRefusal(t, detail?.code, reader, {
                extra: detail ?? undefined,
              });
        return [page.didNotStart(when(box.at)), join(why, again) || undefined];
      }
      case "first":
        return task.schedule_type === "once"
          ? [copy.runsOnce(when(box.at)), isOwner ? page.tryIt : undefined]
          : [page.first(when(box.at)), isOwner ? page.tryIt : undefined];
      case "next":
        return [
          next
            ? (task.schedule_type === "once" ? copy.runsOnce : copy.runsNext)(
                when(box.at),
              )
            : undefined,
          box.last
            ? (box.last.kind === "done" ? copy.lastDone : page.lastStopped)(
                when(box.last.at),
              )
            : undefined,
        ];
    }
  }

  const [first, more] = said();
  const [tone, Icon] =
    box.kind === "didNotStart" || box.kind === "notAllowed"
      ? (["bad", CircleAlertIcon] as const)
      : box.kind === "skipped"
        ? (["warn", SkipForwardIcon] as const)
        : ["off", "paused", "synthPaused", "held", "holding"].includes(box.kind)
          ? (["warn", PauseIcon] as const)
          : ([
              "quiet",
              box.kind === "withdrawn" ? InfoIcon : ClockIcon,
            ] as const);
  return (
    <div
      data-task-box={box.kind}
      data-told-next
      className={cn(
        "relative space-y-3 rounded-xl p-4 pl-11 wrap-anywhere",
        LOOK[tone][0],
      )}
    >
      <Icon
        aria-hidden
        className={cn("absolute top-4.5 left-4 size-5", LOOK[tone][1])}
      />
      <div
        ref={focus}
        role="status"
        tabIndex={-1}
        className="space-y-1 outline-none"
      >
        {first && <p>{first}</p>}
        {more && <p>{more}</p>}
      </div>
      {children}
    </div>
  );
}
