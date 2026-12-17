"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronRight, TriangleAlert } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AssignmentRefresh,
  unavailable as accessLost,
} from "@/components/workspace/instances/assignment-refresh";
import { usePersonName } from "@/components/workspace/person-name";
import { getWork } from "@/core/agent-instances/api";
import { getSynth } from "@/core/agent-instances/synths";
import { assignmentTitle } from "@/core/agent-instances/work-presentation";
import type { InboxView, InputRequest } from "@/core/attention/api";
import { useAttention } from "@/core/attention/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function LoadingAttention() {
  const { t } = useI18n();
  return (
    <section aria-label={t.attention.loading} className="space-y-2 px-4 pt-8">
      {[1, 2].map((i) => (
        <Skeleton key={i} className="bg-muted h-16 rounded-xl" />
      ))}
    </section>
  );
}
export function AttentionFailure({ retry }: { retry: () => void }) {
  const { t } = useI18n();
  return (
    <div
      role="alert"
      className="bg-destructive/10 relative mx-4 mt-5 space-y-2 rounded-xl p-3 pl-10 text-sm"
    >
      <TriangleAlert
        aria-hidden
        className="text-destructive absolute top-3 left-3 size-5"
      />
      <p className="font-semibold">{t.attention.loadError}</p>
      <Button variant="outline" onClick={retry}>
        {t.attention.tryAgain}
      </Button>
    </div>
  );
}
export function closedLabel(row: InputRequest) {
  if (row.closed_reason === "withdrawn") return "withdrawn";
  if (row.closed_reason === "superseded")
    return row.purpose === "review" ? "rejected" : "replaced";
  return row.purpose === "review"
    ? "accepted"
    : row.purpose === "decision"
      ? "decided"
      : "checked";
}

function State({ row, view }: { row: InputRequest; view: InboxView }) {
  const {
    t: { attention: c },
  } = useI18n();
  const { user } = useAuth();
  const key = [
    "attention",
    user?.id,
    user?.system_role,
    user?.permissions,
    "context",
    row.instance_id,
  ];
  const synth = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getSynth(row.instance_id, signal),
    enabled: view === "all" && row.state !== "closed",
    staleTime: 30000,
    retry: false,
    refetchInterval: 30000,
  });
  const active = useQuery({
    queryKey: [...key, row.work_id],
    queryFn: ({ signal }) => getWork(row.instance_id, row.work_id, signal),
    enabled: view !== "pending" && row.state === "answered",
    retry: false,
    refetchInterval: 30000,
  });
  const owner = usePersonName(
    synth.data?.access === "shared" ? (synth.data.owner_id ?? "") : "",
    "sentence",
  );
  if (view === "pending") return null;
  const running = active.data?.attempt?.status;
  function label() {
    if (row.state === "closed") return c[closedLabel(row)];
    if (synth.data?.owner_id === null) return c.ownerless;
    if (row.state === "answered")
      return running === "running" || running === "starting"
        ? c.working(row.instance_name)
        : c.notResumed;
    if (synth.data?.access === "owner") return c.pending;
    if (owner) return c.waiting(owner);
    return null;
  }
  const value = label();
  return value ? (
    <>
      <strong className="text-foreground">{value}</strong> ·{" "}
    </>
  ) : null;
}

type ListProps = {
  selected: { request?: string; work?: string } | null;
  open: (row: InputRequest) => void;
};
const views = ["pending", "answered", "all"] as const;
export function AttentionList({ selected, open }: ListProps) {
  const {
    locale,
    t: { attention: c },
  } = useI18n();
  const [view, setView] = useState<InboxView>("pending");
  const query = useAttention(view);
  const [pages, setPages] = useState(1);
  const tabs = useRef<HTMLDivElement>(null);
  const restore = useRef(false);
  function choose(next: InboxView) {
    if (next !== view) {
      setPages(1);
      setView(next);
      restore.current = true;
    }
  }
  const loading = query.isPending;
  useLayoutEffect(() => {
    if (!loading && restore.current && tabs.current) {
      restore.current = false;
      tabs.current
        .querySelector<HTMLElement>('[aria-selected="true"]')
        ?.focus();
    }
  }, [loading, view, query.isError]);
  if (loading) return <LoadingAttention />;
  if (!query.data || accessLost(query.error))
    return (
      <AttentionFailure
        retry={() => {
          restore.current = true;
          void query.refetch();
        }}
      />
    );
  const count = query.data.counts.pending;
  return (
    <>
      {query.isRefetchError && (
        <AssignmentRefresh retry={() => void query.refetch()} />
      )}
      <div
        ref={tabs}
        role="tablist"
        aria-label={c.title}
        className="flex w-full shrink-0 justify-between overflow-x-auto border-b px-3 pt-4 text-sm"
      >
        {views.map((name, i) => (
          <button
            type="button"
            key={name}
            role="tab"
            aria-selected={name === view}
            aria-controls="attention-rows"
            tabIndex={name === view ? 0 : -1}
            className={cn(
              "control-target shrink-0 border-b-2 px-2 whitespace-nowrap",
              name === view
                ? "border-primary text-foreground font-semibold"
                : "text-muted-foreground border-transparent",
            )}
            onClick={() => choose(name)}
            onKeyDown={(event) => {
              if (event.key !== "ArrowRight" && event.key !== "ArrowLeft")
                return;
              event.preventDefault();
              choose(views[(i + (event.key === "ArrowLeft" ? 2 : 1)) % 3]!);
            }}
          >
            {c[name]}
            {name === "pending" && count > 0 && (
              <span className="ml-1 font-normal"> {count}</span>
            )}
          </button>
        ))}
      </div>
      <section
        id="attention-rows"
        role="tabpanel"
        aria-label={c[view]}
        className="min-w-0 space-y-3 p-4 text-sm wrap-anywhere"
      >
        {!query.data.requests.length ? (
          view === "pending" ? (
            <>
              <p className="text-base font-semibold">{c.emptyPending}</p>
              <p>{c.emptyHelp}</p>
            </>
          ) : (
            <p>{view === "answered" ? c.emptyAnswered : c.empty}</p>
          )
        ) : (
          <>
            {view !== "pending" && (
              <p className="text-muted-foreground">
                {view === "answered" ? c.answeredHelp : c.allHelp}
              </p>
            )}
            <Rows
              key={view}
              view={view}
              selected={selected}
              open={open}
              offset={0}
              pages={pages}
              more={() => setPages((n) => n + 1)}
              date={
                new Intl.DateTimeFormat(locale, {
                  month: "short",
                  day: "numeric",
                })
              }
              seen={new Set()}
            />
          </>
        )}
      </section>
    </>
  );
}

function Rows(
  props: ListProps & {
    view: InboxView;
    offset: number;
    pages: number;
    more: () => void;
    seen: Set<string>;
    date: Intl.DateTimeFormat;
  },
) {
  const { view, offset, pages, more, selected, open, date } = props;
  const {
    t: { attention: c },
  } = useI18n();
  const query = useAttention(view, offset, undefined, offset > 0);
  const group = useRef<HTMLDivElement>(null);
  const pending = useRef(offset > 0 && view === "all");
  const data = query.data;
  const next = !!data?.has_more && (view !== "all" || pages * 50 > offset + 50);
  useLayoutEffect(() => {
    if (pending.current && data && group.current) {
      pending.current = false;
      (
        group.current.querySelector<HTMLElement>("[data-older]") ??
        group.current.querySelector<HTMLElement>("[data-input-row]")
      )?.focus();
    }
  }, [data]);
  if (query.isPending) return <p role="status">{c.loading}</p>;
  if (!data || accessLost(query.error))
    return <AttentionFailure retry={() => void query.refetch()} />;
  const seen = new Set(props.seen);
  return (
    <div ref={group} className="space-y-2">
      {offset > 0 && query.isRefetchError && (
        <AssignmentRefresh retry={() => void query.refetch()} />
      )}
      {data.requests.map((row) => {
        if (seen.has(row.id)) return null;
        seen.add(row.id);
        const current = selected?.request
          ? selected.request === row.id
          : selected?.work === row.work_id && row.state !== "closed";
        return (
          <button
            data-theme-part="card"
            type="button"
            data-input-row={row.id}
            key={row.id}
            aria-current={current || undefined}
            onClick={() => open(row)}
            className={cn(
              "control-target bg-card flex w-full items-center justify-between gap-3 rounded-xl border px-3 py-3 text-left wrap-anywhere",
              current && "border-primary bg-accent",
            )}
          >
            <span className="min-w-0 space-y-1">
              <span className="bg-muted block w-fit rounded-full border px-2 py-0.5 text-xs font-semibold">
                {row.purpose === "information" ? c.question : c[row.purpose]}
              </span>
              <span className="line-clamp-2 text-[15px] leading-5 font-semibold">
                {row.purpose === "review"
                  ? assignmentTitle(row.work_objective)
                  : row.question}
              </span>
              <span className="text-muted-foreground block text-xs leading-5">
                <State view={view} row={row} />
                {row.instance_name} ·{" "}
                <time dateTime={row.updated_at}>
                  {date.format(new Date(row.updated_at))}
                </time>
              </span>
            </span>
            <ChevronRight aria-hidden className="size-4 shrink-0" />
          </button>
        );
      })}
      {next ? (
        <Rows {...props} offset={offset + 50} seen={seen} />
      ) : data.has_more ? (
        <Button data-older variant="outline" className="w-full" onClick={more}>
          {c.older}
        </Button>
      ) : null}
    </div>
  );
}
