"use client";

import { useQueries } from "@tanstack/react-query";
import {
  ChevronRight,
  CircleAlert,
  CircleQuestionMark,
  FileText,
  Square,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import { usePersonName } from "@/components/workspace/person-name";
import { getWork } from "@/core/agent-instances/api";
import { dayText } from "@/core/agent-instances/dates";
import { getSynth } from "@/core/agent-instances/synths";
import { assignmentTitle } from "@/core/agent-instances/work-presentation";
import type { InboxView } from "@/core/attention/api";
import {
  addOpened,
  useAttentionEntries,
  withOpened,
  type AttentionEntry,
  type TaskEntry,
} from "@/core/attention/entries";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { attentionTasksTranslations } from "@/core/i18n/locales/attention-tasks";
import { cn } from "@/lib/utils";

import {
  AttentionFailure,
  AttentionTabs,
  closedLabel,
  LoadingAttention,
  State,
  type ListProps,
  type Selected,
} from "./inbox";

function isCurrent(entry: AttentionEntry, selected: Selected | null) {
  if (!selected) return false;
  if (entry.kind === "request")
    return selected.request
      ? selected.request === entry.key
      : selected.work === entry.request.work_id &&
          (entry.request.state !== "closed" || !!entry.to_resume);
  return entry.work_id
    ? selected.work === entry.work_id
    : !!entry.time_id && selected.time === entry.time_id;
}

/** The list keeps the words of what was opened, so it asks on whether the reader may read them. */
function useStillOpen(opened: readonly TaskEntry[]) {
  const { user } = useAuth();
  const reads = useQueries({
    queries: opened.map(({ synth, work_id }) => ({
      queryKey: [
        "attention",
        user?.id,
        user?.system_role,
        user?.permissions,
        "context",
        synth.id,
        "opened",
        work_id,
      ],
      queryFn: async ({ signal }: { signal: AbortSignal }) =>
        (await readAccessible<unknown>(
          work_id
            ? getWork(synth.id, work_id, signal)
            : getSynth(synth.id, signal),
        )) !== null,
      retry: false,
      staleTime: 0,
      gcTime: 0,
      refetchInterval: 30000,
    })),
  });
  const gone = new Set(
    opened.filter((_, at) => reads[at]?.data === false).map(({ key }) => key),
  );
  return ({ key }: TaskEntry) => !gone.has(key);
}

/** Questions, results and failed times in one list. */
export function EntryList({ selected, open }: ListProps) {
  const {
    t: { attention: c },
  } = useI18n();
  const [view, setView] = useState<InboxView>("pending");
  // Lives as long as the page: what was opened here stays in its place, so that nothing moves under the finger.
  const [opened, setOpened] = useState<readonly TaskEntry[]>([]);
  const query = useAttentionEntries(view);
  const mayOpen = useStillOpen(opened);
  const tabs = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const nothing = useRef<HTMLParagraphElement>(null);
  const restore = useRef(false);
  /** How many rows there were when older ones were asked for. */
  const asked = useRef<number | null>(null);

  const loading = query.isPending;
  const pages = query.data?.pages.flatMap((page) => page ?? []) ?? [];
  const keys = new Set<string>();
  // Between the reads of two pages an entry can move from one to the other.
  const entries = pages
    .flatMap((page) => page.entries)
    .filter((entry) => !keys.has(entry.key) && keys.add(entry.key));
  const rows =
    view === "pending" ? withOpened(entries, opened.filter(mayOpen)) : entries;
  const shown =
    view === "pending"
      ? rows.find(
          (entry): entry is TaskEntry =>
            entry.kind !== "request" && isCurrent(entry, selected),
        )
      : undefined;
  useLayoutEffect(() => {
    if (shown) setOpened((before) => addOpened(before, shown));
  }, [shown]);

  const { hasNextPage, isFetching, isFetchNextPageError, fetchNextPage } =
    query;
  useEffect(() => {
    if (view !== "all" && hasNextPage && !isFetching && !isFetchNextPageError)
      void fetchNextPage();
    // Also after each page: a quick answer changes nothing else here.
  }, [
    view,
    hasNextPage,
    isFetching,
    isFetchNextPageError,
    fetchNextPage,
    query.data,
  ]);
  useLayoutEffect(() => {
    if (!loading && restore.current) {
      restore.current = false;
      tabs.current
        ?.querySelector<HTMLElement>('[aria-selected="true"]')
        ?.focus();
    }
  }, [loading, view, query.isError]);
  useLayoutEffect(() => {
    if (asked.current === null || rows.length <= asked.current) return;
    list.current
      ?.querySelectorAll<HTMLElement>("[data-input-row]")
      [asked.current]?.focus();
    asked.current = null;
  }, [rows.length]);
  const had = useRef<string>(undefined);
  const order = useRef<string[]>([]);
  useLayoutEffect(() => {
    const before = order.current;
    order.current = rows.map(({ key }) => key);
    const at = before.indexOf(had.current ?? "");
    if (at < 0 || order.current.includes(had.current!)) return;
    had.current = undefined;
    if (document.activeElement !== document.body) return;
    // The row that had the focus is gone.
    const next =
      before.slice(at).find((key) => order.current.includes(key)) ??
      order.current.at(-1);
    (next
      ? list.current?.querySelector<HTMLElement>(`[data-input-row="${next}"]`)
      : nothing.current
    )?.focus();
  });

  if (loading) return <LoadingAttention />;
  const first = pages[0];
  if (!first)
    return (
      <AttentionFailure
        retry={() => {
          restore.current = true;
          void query.refetch();
        }}
      />
    );
  return (
    <>
      {query.isRefetchError && (
        <AssignmentRefresh retry={() => void query.refetch()} />
      )}
      <AttentionTabs
        ref={tabs}
        view={view}
        count={first.counts.pending}
        choose={(next) => {
          if (next === view) return;
          asked.current = null;
          restore.current = true;
          setView(next);
        }}
      />
      <section
        id="attention-rows"
        role="tabpanel"
        aria-label={c[view]}
        className="min-w-0 space-y-3 p-4 text-sm wrap-anywhere"
      >
        {!rows.length ? (
          view === "pending" ? (
            <>
              <p
                ref={nothing}
                tabIndex={-1}
                className="text-base font-semibold outline-none"
              >
                {c.emptyPending}
              </p>
              <p>{c.emptyTasksHelp}</p>
            </>
          ) : (
            <p>{view === "answered" ? c.emptyAnswered : c.emptyEverything}</p>
          )
        ) : (
          <>
            {view === "answered" && (
              <p className="text-muted-foreground">{c.answeredHelp}</p>
            )}
            <ul
              ref={list}
              className="divide-y border-y"
              onFocus={({ target }) => {
                had.current = target.dataset.inputRow;
              }}
              onBlur={({ target }) => {
                if (target.isConnected) had.current = undefined;
              }}
            >
              {rows.map((entry) => (
                <li key={entry.key}>
                  <EntryRow
                    entry={entry}
                    view={view}
                    opened={!keys.has(entry.key)}
                    current={isCurrent(entry, selected)}
                    open={open}
                  />
                </li>
              ))}
            </ul>
          </>
        )}
        {isFetchNextPageError ? (
          <AttentionFailure retry={() => void fetchNextPage()} />
        ) : (
          hasNextPage &&
          view === "all" && (
            <Button
              variant="outline"
              className="w-full"
              aria-disabled={query.isFetchingNextPage}
              onClick={() => {
                if (query.isFetchingNextPage) return;
                asked.current = rows.length;
                void fetchNextPage();
              }}
            >
              {c.older}
            </Button>
          )
        )}
      </section>
    </>
  );
}

function EntryRow({
  entry,
  view,
  opened,
  current,
  open,
}: {
  entry: AttentionEntry;
  view: InboxView;
  /** It only keeps its place and counts no more. */
  opened: boolean;
  current: boolean;
  open: ListProps["open"];
}) {
  const {
    locale,
    t: { attention: c },
  } = useI18n();
  const texts = attentionTasksTranslations(locale);
  const request = entry.kind === "request" ? entry.request : null;
  // Whoever has the task in hand knows for whom it is.
  const giver = request?.mine === null ? (request.giver_id ?? "") : "";
  const by = entry.kind === "stopped" ? (entry.by ?? "") : "";
  const person = usePersonName(giver || by, true) ?? "…";
  const closed = request?.state === "closed";
  const resumes = entry.kind === "request" && !!entry.to_resume;
  let kind: string, title: string, beneath: string;
  let address: Selected;
  if (entry.kind === "request") {
    const { purpose, question, work_objective, instance_name } = entry.request;
    kind = entry.to_resume
      ? c.notResumed
      : closed
        ? c[closedLabel(entry.request)]
        : purpose === "information"
          ? c.question
          : c[purpose];
    title = purpose === "review" ? assignmentTitle(work_objective) : question;
    beneath = giver ? texts.workingFor(instance_name, person) : instance_name;
    address = entry.to_resume
      ? { synth: entry.request.instance_id, work: entry.request.work_id }
      : { request: entry.key };
  } else {
    kind =
      entry.kind === "unfinished"
        ? c.unfinished
        : entry.kind === "stopped"
          ? texts.stopped
          : view === "all"
            ? c.result
            : c.newResult;
    title = entry.task.id ? entry.task.name : assignmentTitle(entry.task.name);
    const why =
      entry.kind === "unfinished"
        ? texts.why(entry.state, entry.synth.name)
        : undefined;
    beneath = by ? texts.stoppedBy(person) : (why ?? entry.synth.name);
    address = entry.work_id
      ? { synth: entry.synth.id, work: entry.work_id }
      : { task: entry.task.id!, time: entry.time_id! };
  }
  const [Icon, tile] =
    entry.kind === "unfinished"
      ? [CircleAlert, "bg-destructive/10 text-destructive"]
      : entry.kind === "stopped"
        ? [Square, "bg-muted text-muted-foreground"]
        : request && request.purpose !== "review"
          ? [
              CircleQuestionMark,
              "bg-amber-500/15 text-amber-800 dark:text-amber-300",
            ]
          : [FileText, "bg-accent text-primary"];
  return (
    <button
      type="button"
      data-input-row={entry.key}
      aria-current={current || undefined}
      onClick={() => open(entry.key, address)}
      className={cn(
        "control-target flex w-full items-center gap-2.5 px-1 py-2.5 text-left wrap-anywhere",
        current && "bg-accent/60 shadow-primary shadow-[inset_3px_0_0]",
      )}
    >
      <span
        aria-hidden
        className={cn(
          "grid size-8 shrink-0 place-items-center rounded-lg",
          tile,
        )}
      >
        <Icon className="size-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] leading-5">
          <span className="font-semibold">{kind}</span>
          {opened && ` · ${c.opened}`}
        </span>{" "}
        <span className="line-clamp-2 text-[15px] leading-5.5 font-medium">
          {title}
        </span>{" "}
        <span className="text-muted-foreground block text-[13px] leading-5">
          {request && !closed && !resumes && (
            <State view={view} row={request} usable={request.can_answer} />
          )}
          {beneath} ·{" "}
          <time dateTime={entry.at}>{dayText(entry.at, locale)}</time>
        </span>
      </span>
      <ChevronRight aria-hidden className="size-4 shrink-0" />
    </button>
  );
}
