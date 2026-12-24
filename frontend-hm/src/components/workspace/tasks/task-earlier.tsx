"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import {
  CheckIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  CircleHelpIcon,
  OctagonIcon,
  SquareIcon,
  type LucideIcon,
} from "lucide-react";
import { useId, useLayoutEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { usePersonNames } from "@/components/workspace/person-name";
import { scheduleSentenceStart } from "@/components/workspace/scheduled-task-list";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import {
  listEarlier,
  type SynthTaskDetail,
  type TaskTime,
} from "@/core/synth-tasks/api";
import { cn } from "@/lib/utils";

import { taskTimeFormat } from "./task-times";

/** The times before the newest work, twenty at once. Without one there is nothing to see. */
export function TaskEarlier({
  task,
  open,
}: {
  task: SynthTaskDetail;
  open: (time: string) => void;
}) {
  const { locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const { user } = useAuth();
  const title = useId();
  const list = useRef<HTMLUListElement>(null);
  const firstNew = useRef<number | null>(null);
  const query = useInfiniteQuery({
    queryKey: ["synth-tasks", user?.id, "earlier", task.id],
    initialPageParam: "",
    queryFn: ({ pageParam, signal }) =>
      listEarlier(task.id, pageParam ? { cursor: pageParam } : {}, signal),
    getNextPageParam: ({ next_cursor }) => next_cursor ?? undefined,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 15_000,
  });
  const times = query.data?.pages.flatMap((page) => page.times) ?? [];
  const people = usePersonNames(
    times.flatMap(({ pressed_by }) => pressed_by ?? []),
    true,
  );
  useLayoutEffect(() => {
    const row =
      firstNew.current === null
        ? null
        : list.current?.children[firstNew.current]?.firstElementChild;
    if (!(row instanceof HTMLElement)) return;
    row.focus();
    firstNew.current = null;
  }, [times.length]);

  if (query.isLoadingError)
    return (
      <div role="alert" className="space-y-2">
        <p>{copy.historyFailed}</p>
        <Button variant="outline" onClick={() => void query.refetch()}>
          {copy.retry}
        </Button>
      </div>
    );
  if (!times.length) return null;
  return (
    <section aria-labelledby={title} className="space-y-2">
      <h3 id={title} className="font-semibold">
        {page.earlier}
      </h3>
      <ul ref={list} className="divide-y border-y">
        {times.map((time) => (
          <li key={time.id}>
            <Row
              task={task}
              time={time}
              person={
                time.pressed_by ? (people.get(time.pressed_by) ?? "…") : null
              }
              open={() => open(time.id)}
            />
          </li>
        ))}
      </ul>
      {query.hasNextPage && (
        <Button
          variant="outline"
          // Disabled it would let go of the focus.
          aria-disabled={query.isFetchingNextPage}
          className="aria-disabled:opacity-50"
          onClick={() => {
            if (query.isFetchingNextPage) return;
            firstNew.current = times.length;
            void query.fetchNextPage();
          }}
        >
          {query.isFetchNextPageError ? copy.retry : copy.showOlder}
        </Button>
      )}
      {query.isFetchNextPageError && <p role="alert">{copy.historyFailed}</p>}
    </section>
  );
}

function Row({
  task,
  time,
  person,
  open,
}: {
  task: SynthTaskDetail;
  time: TaskTime;
  person: string | null;
  open: () => void;
}) {
  const { locale } = useI18n();
  const { when } = taskTimeFormat(
    task,
    locale,
    scheduledTaskOverviewTranslations(locale),
  );
  const [Icon, words] = useWords(task, time, person);
  const content = (
    <>
      <Icon aria-hidden className="size-4 shrink-0" />
      <span className="min-w-0 flex-1 wrap-anywhere">
        <span className="block">
          {scheduleSentenceStart(when(time.at), locale)}
        </span>
        <span
          className={cn(
            "text-muted-foreground block text-sm",
            // Only a result goes on where the row leads to; a reason is said whole.
            time.result && "line-clamp-2",
          )}
        >
          {words}
        </span>
      </span>
    </>
  );
  const className = "flex min-h-[60px] w-full items-center gap-3 px-1 py-2";
  return time.work_id ? (
    <button
      type="button"
      data-time={time.id}
      className={cn(className, "hover:bg-muted/50 text-left")}
      onClick={open}
    >
      {content}
      <ChevronRightIcon
        aria-hidden
        className="text-muted-foreground size-4 shrink-0"
      />
    </button>
  ) : (
    // Nothing was worked on, so there is nothing to open.
    <div tabIndex={-1} className={className}>
      {content}
    </div>
  );
}

function useWords(
  task: SynthTaskDetail,
  { at, state, skipped, result }: TaskTime,
  person: string | null,
): [LucideIcon, string] {
  const { locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const { day, when } = taskTimeFormat(task, locale, copy);
  if (skipped) {
    const held = skipped.held_at && day(skipped.held_at);
    const why =
      skipped.reason === "synth_paused"
        ? page.why.paused(task.synth.name)
        : skipped.reason === "working"
          ? page.why.working(task.synth.name)
          : held &&
            (skipped.reason === "question"
              ? page.why.question(held)
              : page.why.notResumed(held));
    if (!why) return [OctagonIcon, page.skipped(when(at))];
    const last = day(skipped.last_at);
    return [
      OctagonIcon,
      skipped.count > 1
        ? page.missedTimes(
            skipped.count,
            last,
            last === copy.yesterday || last === copy.today,
            why,
          )
        : page.missed(why),
    ];
  }
  const [icon, ended] = ((): [LucideIcon, string] => {
    switch (state) {
      case "result":
      case "review":
        return [CheckIcon, page.row.done];
      case "question":
      case "answered":
        return [CircleHelpIcon, page.row.asked];
      case "stopped":
        return [SquareIcon, page.row.stopped];
      case "could_not_start":
      case "waited_too_long":
      case "synth_paused":
        return [
          CircleAlertIcon,
          assignmentPagesTranslations(locale).row.didNotStart,
        ];
      default:
        return [CircleAlertIcon, page.row.didNotFinish];
    }
  })();
  const row = person === null ? ended : page.startedBy(ended, person);
  const first = result
    ?.split("\n")
    .find((line) => line.trim())
    ?.trim();
  return [icon, first ? page.followed(row, first) : row];
}
