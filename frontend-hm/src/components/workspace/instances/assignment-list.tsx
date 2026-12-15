"use client";

import { ChevronRight, Plus, TriangleAlert } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { groupAssignments } from "@/core/agent-instances/work-presentation";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { cn } from "@/lib/utils";

export function AssignmentList({
  reader,
  records,
  loading,
  failed,
  retry,
  canCreate,
  creationRefusal,
  create,
  selected,
  select,
  finishedCount,
  hasNextPage,
  loadingOlder,
  showOlder,
}: {
  reader: RefusalReader;
  records: readonly WorkRecord[];
  loading: boolean;
  failed: boolean;
  retry: () => void;
  canCreate: boolean;
  creationRefusal: string | null;
  create: () => void;
  selected: string | null;
  select: (id: string) => void;
  finishedCount: number;
  hasNextPage: boolean;
  loadingOlder: boolean;
  showOlder: (hidden: number) => void;
}) {
  const { locale, t } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const id = useId();
  const { waiting, open, done } = groupAssignments(records);
  const hidden = Math.max(0, done.length - finishedCount);
  const waitingTitle = reader.isOwner
    ? copy.waitingForYou
    : reader.owner === null
      ? copy.waitingForOwner
      : copy.waitingFor(reader.owner);
  const groups = [
    {
      id: "waiting",
      title: waitingTitle,
      total: waiting.length,
      rows: waiting,
    },
    { id: "open", title: copy.open, total: open.length, rows: open },
    {
      id: "done",
      title: copy.done,
      total: done.length,
      rows: done.slice(0, finishedCount),
    },
  ];
  const dates = new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
  });

  return (
    <section
      aria-label={t.agentWork.title}
      className="min-w-0 space-y-5"
      tabIndex={-1}
      data-assignment-list
    >
      {canCreate && (
        <div className="space-y-2">
          <Button
            className="w-full lg:w-auto"
            aria-disabled={!!creationRefusal}
            aria-describedby={creationRefusal ? `${id}-create` : undefined}
            onClick={() => {
              if (!creationRefusal) create();
            }}
          >
            <Plus aria-hidden />
            {copy.newAssignment}
          </Button>
          {creationRefusal && (
            <p
              id={`${id}-create`}
              className="text-muted-foreground text-sm wrap-anywhere"
            >
              {creationRefusal}
            </p>
          )}
        </div>
      )}
      {loading ? (
        <div role="status" aria-label={copy.loading} className="space-y-2">
          <Skeleton className="h-16 rounded-xl" />
          <Skeleton className="h-16 rounded-xl" />
          <Skeleton className="h-16 rounded-xl" />
        </div>
      ) : failed ? (
        <div className="bg-destructive/10 relative space-y-2 rounded-xl p-4 pl-11">
          <TriangleAlert
            aria-hidden
            className="text-destructive absolute top-4 left-4 size-5"
          />
          <p role="alert" className="font-semibold">
            {copy.loadFailed}
          </p>
          <Button variant="outline" onClick={retry}>
            {copy.retry}
          </Button>
        </div>
      ) : (
        <>
          {reader.owner === null && (
            <p className="text-muted-foreground text-sm wrap-anywhere">
              {copy.ownerless(reader.name)}
            </p>
          )}
          {records.length === 0 && (
            <div className="space-y-1">
              <h2 className="font-semibold">{copy.empty}</h2>
              <p className="text-muted-foreground text-sm wrap-anywhere">
                {copy.emptyHelp(reader.name)}{" "}
                {reader.isOwner
                  ? copy.questionsForYou
                  : reader.owner && copy.questionsForOwner(reader.owner)}
              </p>
            </div>
          )}
          {groups.map(
            (group) =>
              group.rows.length > 0 && (
                <div className="space-y-2" key={group.id}>
                  <h2
                    id={`${id}-${group.id}`}
                    className="text-lg font-semibold wrap-anywhere"
                  >
                    {group.title}{" "}
                    <span className="text-muted-foreground text-sm font-normal">
                      {group.total}
                    </span>
                  </h2>
                  <ul
                    aria-labelledby={`${id}-${group.id}`}
                    className="space-y-2"
                  >
                    {group.rows.map((row) => {
                      const date = row.date
                        ? dates.format(new Date(row.date))
                        : null;
                      const current = row.id === selected;
                      return (
                        <li key={row.id}>
                          <Button
                            variant="outline"
                            data-assignment-row={row.id}
                            aria-current={current || undefined}
                            className={cn(
                              "bg-card h-auto min-h-16 w-full justify-between gap-3 rounded-xl px-3 py-2.5 text-left whitespace-normal",
                              current && "border-primary bg-accent",
                            )}
                            onClick={() => select(row.id)}
                          >
                            <span className="min-w-0 space-y-0.5 wrap-anywhere">
                              <span className="line-clamp-2 font-semibold">
                                {row.title}
                              </span>
                              <span className="text-muted-foreground block text-xs">
                                {row.state === "due" && date ? (
                                  copy.due(date)
                                ) : (
                                  <>
                                    <span className="text-foreground font-semibold">
                                      {row.state === "due"
                                        ? copy.row.notStarted
                                        : copy.row[row.state]}
                                    </span>
                                    {date && (
                                      <>
                                        {" "}
                                        ·{" "}
                                        <time dateTime={row.date ?? undefined}>
                                          {date}
                                        </time>
                                      </>
                                    )}
                                  </>
                                )}
                              </span>
                            </span>
                            <ChevronRight
                              aria-hidden
                              className="text-muted-foreground shrink-0"
                            />
                          </Button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ),
          )}
          {(hidden > 0 || hasNextPage) && (
            <Button
              variant="outline"
              className="w-full"
              aria-busy={loadingOlder}
              disabled={loadingOlder}
              onClick={() => showOlder(hidden)}
            >
              {loadingOlder
                ? t.common.loading
                : hidden
                  ? copy.showOlderCount(hidden)
                  : copy.showOlder}
            </Button>
          )}
        </>
      )}
    </section>
  );
}
