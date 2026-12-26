"use client";

import { useInfiniteQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ActorName } from "@/components/workspace/actor-name";
import { workHistory, type WorkEvent } from "@/core/agent-instances/api";
import { assignmentTime } from "@/core/agent-instances/dates";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

import { WorkSources } from "./work-sources";

const PAGE_SIZE = 50;

export function AssignmentHistory({
  instance,
  work,
  reader,
  queryKey,
}: {
  instance: SynthDetail;
  work: string;
  reader: RefusalReader;
  queryKey: unknown[];
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const history = useInfiniteQuery({
    queryKey: [...queryKey, "assignment-history", work],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => {
      const { events } = await workHistory(
        instance.id,
        work,
        pageParam,
        signal,
        PAGE_SIZE + 1,
      );
      return {
        entries: events.slice(0, PAGE_SIZE),
        more: events.length > PAGE_SIZE,
      };
    },
    getNextPageParam: (page, _pages, offset) =>
      page.more ? offset + PAGE_SIZE : undefined,
    retry: false,
    gcTime: 0,
  });
  const events = history.data?.pages.flatMap((page) => page.entries) ?? [];

  function eventTitle(event: WorkEvent) {
    switch (event.action) {
      case "request_input":
        return event.record.blocker?.kind === "decision"
          ? copy.event.requestedDecision
          : copy.event.requestInput;
      case "human_response":
      case "input":
        return copy.event.replied;
      case "assess_input":
        return copy.event.checked;
      case "accept":
        return copy.event.accepted;
      default:
        return Object.hasOwn(t.agentWork.event, event.action)
          ? t.agentWork.event[event.action as keyof typeof t.agentWork.event]
          : t.agentWork.event.other;
    }
  }

  if (history.isPending) return <p role="status">{t.common.loading}</p>;
  return (
    <div className="space-y-3">
      {history.isError && (
        <div className="space-y-2">
          <p role="alert">{copy.historyFailed}</p>
          <Button
            variant="outline"
            onClick={() =>
              void (history.isFetchNextPageError
                ? history.fetchNextPage()
                : history.refetch())
            }
          >
            {copy.retry}
          </Button>
        </div>
      )}
      {!history.isError && events.length === 0 && <p>{copy.historyEmpty}</p>}
      {events.length > 0 && (
        <ol
          data-theme-part="card"
          className="border-border divide-border divide-y rounded-lg border"
        >
          {events.map((event) => {
            const detail =
              event.record.outcome?.statement ??
              event.report?.statement ??
              event.note;
            const sources =
              event.record.outcome?.sources ?? event.report?.sources ?? [];
            const summary = (
              <span className="flex flex-wrap items-center gap-x-2 text-sm">
                <strong className="w-full text-base font-medium">
                  {eventTitle(event)}
                </strong>
                <ActorName
                  id={event.actor_id}
                  kind={event.actor_kind}
                  instance={instance}
                />
                <time
                  className="text-muted-foreground"
                  dateTime={event.created_at}
                >
                  {assignmentTime(event.created_at, locale)}
                </time>
              </span>
            );
            return (
              <li key={event.id} className="min-w-0 wrap-anywhere">
                {detail || sources.length ? (
                  <details>
                    <summary className="control-target flex cursor-pointer items-center p-2">
                      {summary}
                    </summary>
                    <div className="space-y-2 p-2">
                      {detail && (
                        <p className="whitespace-pre-wrap">{detail}</p>
                      )}
                      <WorkSources
                        sources={sources}
                        instance={instance}
                        reader={reader}
                      />
                    </div>
                  </details>
                ) : (
                  <div className="p-2">{summary}</div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {history.hasNextPage && !history.isFetchNextPageError && (
        <Button
          variant="outline"
          disabled={history.isFetchingNextPage}
          aria-busy={history.isFetchingNextPage}
          onClick={() => void history.fetchNextPage()}
        >
          {copy.olderEvents}
        </Button>
      )}
    </div>
  );
}
