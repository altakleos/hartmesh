"use client";

import { ChevronRight, Plus, TriangleAlert } from "lucide-react";
import { useId, useRef, useLayoutEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePersonNames } from "@/components/workspace/person-name";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { groupAssignments } from "@/core/agent-instances/work-presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import type { OthersTask, SynthTask } from "@/core/synth-tasks/api";
import { cn } from "@/lib/utils";

import { NARROW_BUTTON } from "./narrow-button";
import { OthersTaskRow } from "./others-task";
import {
  mergeTasks,
  TaskListRow,
  waitsFor,
  type ListRow,
} from "./task-list-rows";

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
  olderFailed,
  loadingOlder,
  showOlder,
  tasks,
  others = [],
  olderOthers,
  openTask,
}: {
  reader: RefusalReader;
  records: readonly WorkRecord[];
  /** Those at set times. Without them the list stays as released. */
  tasks?: SynthTask[];
  /** Closed tasks of other people, which only the synth's owner hears of. */
  others?: OthersTask[];
  /** Where there are more of them than these. */
  olderOthers?: { show: () => void; loading: boolean; failed: boolean };
  /** For one that has no piece of work yet. */
  openTask?: (task: SynthTask) => void;
  loading: boolean;
  failed: boolean;
  retry: () => void;
  canCreate: boolean;
  creationRefusal: string | null;
  create: () => void;
  selected: string | null;
  select: (id: string) => void;
  finishedCount: number;
  olderFailed: boolean;
  loadingOlder: boolean;
  showOlder: () => Promise<void>;
}) {
  const { locale, t } = useI18n();
  const { user } = useAuth();
  const texts = taskListsTranslations(locale);
  const released = assignmentPagesTranslations(locale);
  const copy = tasks
    ? {
        ...released,
        newAssignment: taskFormTranslations(locale).newTask,
        loading: texts.loading,
        empty: texts.noTasks,
      }
    : released;
  const id = useId();
  const [shown, setShown] = useState(5);
  const work = groupAssignments(records, true);
  const { waiting, scheduled, open, done, ended } = tasks
    ? mergeTasks(tasks, work, finishedCount, shown)
    : { ...work, scheduled: [], ended: finishedCount };
  const givers = new Map<string, string>();
  for (const { id, giver_id, creator_id } of tasks ? records : []) {
    const giver = giver_id ?? creator_id;
    if (giver !== user?.id) givers.set(id, giver);
  }
  const recordOf = new Map(records.map((record) => [record.id, record]));
  const whom = (row: ListRow) =>
    waitsFor(row, recordOf.get(row.id), user?.id, reader);
  // Those that wait for the reader first, then person by person.
  const waitingBy = new Map<string | null | undefined, ListRow[]>();
  for (const row of waiting) {
    const id = whom(row);
    waitingBy.set(id, [...(waitingBy.get(id) ?? []), row]);
  }
  const waitingFor = [...waitingBy].sort(
    ([one], [other]) => Number(other === user?.id) - Number(one === user?.id),
  );
  const names = usePersonNames([
    ...new Set([
      ...givers.values(),
      ...[...waitingBy.keys()].flatMap((id) =>
        id && id !== user?.id ? [id] : [],
      ),
    ]),
  ]);
  const waitsOf = (id: string | null | undefined) =>
    id === undefined
      ? { forYou: reader.isOwner, name: reader.owner }
      : {
          forYou: id === user?.id,
          name: id && (names.get(id) ?? "…"),
        };
  const hidden = Math.max(0, ended - done.length);
  const list = useRef<HTMLElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const pressed = useRef<Set<string> | null>(null);
  useLayoutEffect(() => {
    if (loadingOlder || !pressed.current) return;
    const previous = pressed.current;
    const added = done.find((row) => !previous.has(row.id));
    if (!added && !olderFailed) return;
    pressed.current = null;
    if (button.current) button.current.focus({ preventScroll: true });
    else if (added) {
      const id = "task" in added ? added.task.id : added.id;
      list.current
        ?.querySelector<HTMLElement>(`[data-assignment-row="${id}"]`)
        ?.focus();
    }
  });
  const othersPressed = useRef<number | null>(null);
  const othersMore = !!olderOthers;
  useLayoutEffect(() => {
    const before = othersPressed.current;
    if (before === null || (others.length <= before && othersMore)) return;
    othersPressed.current = null;
    // The button went with the last page and had the focus.
    const added = others[before];
    if (added && !othersMore && document.activeElement === document.body)
      list.current
        ?.querySelector<HTMLElement>(`[data-assignment-row="${added.id}"]`)
        ?.focus();
  }, [others, othersMore]);
  const groups: {
    id: string;
    title: string;
    total: number | string;
    rows: (ListRow | { id: string; others: OthersTask })[];
  }[] = [
    ...waitingFor.map(([whose, rows]) => {
      const { forYou, name } = waitsOf(whose);
      return {
        id: whose ? `waiting-${whose}` : "waiting",
        title: forYou
          ? copy.waitingForYou
          : name === null
            ? copy.waitingForOwner
            : copy.waitingFor(name),
        total: rows.length,
        rows,
      };
    }),
    {
      id: "scheduled",
      title: texts.scheduled,
      total: scheduled.length,
      rows: scheduled,
    },
    { id: "open", title: copy.open, total: open.length, rows: open },
    {
      id: "others",
      title: texts.others.title,
      total: others.length + (olderOthers ? "+" : ""),
      rows: others.map((task) => ({ id: task.id, others: task })),
    },
    {
      id: "done",
      title: copy.done,
      total: ended,
      rows: done,
    },
  ];
  const dates = new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
  });

  const olderButton = (
    <Button
      variant="outline"
      className="w-full"
      aria-busy={loadingOlder}
      ref={button}
      aria-disabled={loadingOlder}
      onClick={() => {
        if (loadingOlder) return;
        pressed.current = new Set(done.map((row) => row.id));
        setShown(done.length + (done.length < 25 ? 5 : 20));
        if (!tasks || olderFailed || work.done.length < finishedCount)
          void showOlder();
      }}
    >
      {loadingOlder
        ? t.common.loading
        : olderFailed
          ? copy.retry
          : hidden
            ? copy
                .showOlderCount(hidden)
                .replace(String(hidden), hidden.toLocaleString(locale))
            : copy.showOlder}
    </Button>
  );
  return (
    <section
      aria-label={tasks ? texts.tasks : t.agentWork.title}
      className="min-w-0 space-y-5"
      tabIndex={-1}
      ref={list}
      data-assignment-list
    >
      {canCreate && (
        <div className="@container space-y-2">
          <Button
            className={cn("w-full lg:w-auto", NARROW_BUTTON)}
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
        <LoadFailure text={tasks && texts.loadFailed}>
          <Button variant="outline" onClick={retry}>
            {copy.retry}
          </Button>
        </LoadFailure>
      ) : (
        <>
          {reader.owner === null && (
            <p className="text-muted-foreground text-sm wrap-anywhere">
              {copy.ownerless(reader.name)}
            </p>
          )}
          {records.length === 0 &&
            !tasks?.length &&
            !others.length &&
            !olderFailed && (
              <div className="space-y-1">
                <h2 className="font-semibold">{copy.empty}</h2>
                <p className="text-muted-foreground text-sm wrap-anywhere">
                  {tasks ? (
                    reader.isOwner ? (
                      texts.whatForOwner(reader.name)
                    ) : reader.owner ? (
                      texts.whatForOthers(reader.name, reader.owner)
                    ) : (
                      texts.what(reader.name)
                    )
                  ) : (
                    <>
                      {copy.emptyHelp(reader.name)}{" "}
                      {reader.isOwner
                        ? copy.questionsForYou
                        : reader.owner && copy.questionsForOwner(reader.owner)}
                    </>
                  )}
                </p>
              </div>
            )}
          {groups.map(
            (group) =>
              (group.rows.length > 0 ||
                (group.id === "done" && olderFailed)) && (
                <div className="space-y-2" key={group.id}>
                  <h2
                    id={`${id}-${group.id}`}
                    className="text-lg font-semibold wrap-anywhere"
                  >
                    {group.title}{" "}
                    <span className="text-muted-foreground text-sm font-normal">
                      {group.id === "done" && olderFailed && !finishedCount
                        ? null
                        : group.total}
                    </span>
                  </h2>
                  <ul
                    aria-labelledby={`${id}-${group.id}`}
                    className={tasks ? "divide-y border-y" : "space-y-2"}
                  >
                    {group.rows.map((row) => {
                      if ("others" in row)
                        return (
                          <li key={row.id}>
                            <OthersTaskRow
                              task={row.others}
                              current={row.id === selected}
                              select={select}
                            />
                          </li>
                        );
                      if (tasks || "task" in row)
                        return (
                          <li key={"task" in row ? row.task.id : row.id}>
                            <TaskListRow
                              row={row}
                              reader={reader}
                              waits={waitsOf(whom(row))}
                              giver={
                                names.get(givers.get(row.id) ?? "") ?? null
                              }
                              current={row.id === selected}
                              select={select}
                              open={(task) => openTask?.(task)}
                            />
                          </li>
                        );
                      const date = row.date
                        ? dates.format(new Date(row.date))
                        : null;
                      const current = row.id === selected;
                      return (
                        <li key={row.id}>
                          <Button
                            variant="outline"
                            data-theme-part="card"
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
                                {row.state === "working" && row.date ? (
                                  <time dateTime={row.date}>
                                    {copy.workingSince(
                                      new Date(row.date).toLocaleTimeString(
                                        locale,
                                        { timeStyle: "short" },
                                      ),
                                    )}
                                  </time>
                                ) : row.state === "due" && date ? (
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
                  {group.id === "others" && olderOthers && (
                    <Button
                      variant="outline"
                      className="w-full"
                      aria-busy={olderOthers.loading}
                      aria-disabled={olderOthers.loading}
                      aria-describedby={`${id}-${group.id}`}
                      onClick={() => {
                        if (olderOthers.loading) return;
                        othersPressed.current = others.length;
                        olderOthers.show();
                      }}
                    >
                      {olderOthers.loading
                        ? t.common.loading
                        : olderOthers.failed
                          ? copy.retry
                          : copy.showOlder}
                    </Button>
                  )}
                  {group.id === "done" &&
                    (olderFailed ? (
                      <LoadFailure text={tasks && texts.loadFailed}>
                        {olderButton}
                      </LoadFailure>
                    ) : hidden > 0 ? (
                      olderButton
                    ) : null)}
                </div>
              ),
          )}
          {tasks && !reader.isOwner && (
            <p className="text-muted-foreground text-sm wrap-anywhere">
              {texts.yours}
            </p>
          )}
        </>
      )}
    </section>
  );
}

function LoadFailure({
  text,
  children,
}: {
  text?: string;
  children: React.ReactNode;
}) {
  const { locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  return (
    <div className="bg-destructive/10 relative space-y-2 rounded-xl p-4 pl-11">
      <TriangleAlert
        aria-hidden
        className="text-destructive absolute top-4 left-4 size-5"
      />
      <p role="alert" className="font-semibold">
        {text ?? copy.loadFailed}
      </p>
      {children}
    </div>
  );
}
