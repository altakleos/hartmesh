"use client";

import {
  CheckIcon,
  CircleAlertIcon,
  CircleHelpIcon,
  FileIcon,
  PlayIcon,
  SquareIcon,
  XIcon,
  type LucideIcon,
} from "lucide-react";
import type { ReactNode } from "react";

import {
  Strong,
  SynthTaskRow,
  TaskRow,
  type RowTone,
} from "@/components/workspace/tasks/task-row";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import {
  holderOf,
  openRowRank,
  type AssignmentRow,
  type AssignmentRowState,
} from "@/core/agent-instances/work-presentation";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import type { SynthTask } from "@/core/synth-tasks/api";
import { groupTimed, taskEnd, taskStanding } from "@/core/tasks/state";

/** A row of a synth's list: a task at set times, or work without a time. */
export type ListRow = AssignmentRow | { id: string; task: SynthTask };
type Groups = Record<"waiting" | "open" | "done", AssignmentRow[]>;

const asRow = (task: SynthTask): ListRow => ({
  id: task.work_id ?? task.id,
  task,
});

/** Both kinds in one order. What ended is shown newest first, as far as the older work is loaded. */
export function mergeTasks(
  tasks: SynthTask[],
  work: Groups,
  allWork: number,
  shown: number,
) {
  const timed = groupTimed(tasks);
  const rank = (row: ListRow) =>
    "task" in row ? Number(row.task.state !== "working") : openRowRank(row);
  // The server's order of the work stays; each task goes before the work that ended earlier.
  const done: ListRow[] = [...work.done];
  timed.done.sort((one, other) => taskEnd(one) - taskEnd(other));
  for (const task of timed.done) {
    const place = done.findIndex(
      (row) =>
        "task" in row || (row.date && Date.parse(row.date) <= taskEnd(task)),
    );
    done.splice(place < 0 ? done.length : place, 0, asRow(task));
  }
  const count =
    work.done.length < allWork
      ? work.done.length
      : Math.max(shown, work.done.length);
  return {
    waiting: [...timed.waiting.map(asRow), ...work.waiting] as ListRow[],
    scheduled: timed.scheduled.map(asRow),
    open: [...timed.open.map(asRow), ...work.open].sort(
      (one, other) => rank(one) - rank(other),
    ),
    done: done.slice(0, count),
    ended: allWork + timed.done.length,
  };
}

const LOOK: Partial<Record<AssignmentRowState, [LucideIcon, RowTone]>> = {
  question: [CircleHelpIcon, "ask"],
  decision: [CircleHelpIcon, "ask"],
  review: [FileIcon, "plain"],
  working: [PlayIcon, "plain"],
  stopping: [PlayIcon, "plain"],
  checking: [PlayIcon, "plain"],
  failed: [CircleAlertIcon, "bad"],
  noResult: [CircleAlertIcon, "bad"],
  interrupted: [CircleAlertIcon, "bad"],
  didNotStart: [CircleAlertIcon, "bad"],
  stopped: [SquareIcon, "quiet"],
  done: [CheckIcon, "quiet"],
  withdrawn: [XIcon, "quiet"],
  answered: [CircleHelpIcon, "quiet"],
  decided: [CircleHelpIcon, "quiet"],
  changes: [CircleHelpIcon, "quiet"],
};

/**
 * The id of whom a waiting row waits for, null for nobody. Undefined where the
 * server does not say whose the tasks are: then it is the synth's owner.
 */
export function waitsFor(
  row: ListRow,
  record: WorkRecord | undefined,
  user: string | undefined,
  reader: RefusalReader,
): string | null | undefined {
  const task = "task" in row ? row.task : record;
  if (task?.mine === undefined) return undefined;
  // An older question, one without a request, is only for its giver and the synth's owner.
  const asksReader =
    !!task.open_to_everyone &&
    ("task" in row
      ? taskStanding(row.task).kind === "question"
      : row.state !== "review" &&
        (!!record?.human_input_request_id || reader.isOwner));
  if (user && (task.mine || asksReader)) return user;
  return "task" in row
    ? row.task.synth.owner_id
    : holderOf(record!, reader.owner !== null);
}

export function TaskListRow({
  row,
  reader,
  waits: { forYou, name },
  giver,
  current,
  select,
  open,
}: {
  row: ListRow;
  reader: RefusalReader;
  /** Whom it waits for, if it waits: the reader, or somebody by name, or nobody. */
  waits: { forYou: boolean; name: string | null };
  /** Who gave it, where it was not the reader. */
  giver: string | null;
  current: boolean;
  select: (id: string) => void;
  open: (task: SynthTask) => void;
}) {
  const { locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const texts = taskListsTranslations(locale);
  if ("task" in row)
    return (
      <SynthTaskRow
        task={row.task}
        mine={reader.isOwner}
        owner={reader.owner}
        asked={forYou}
        selected={current}
        // Its work can be another one by the time somebody comes back to it.
        data-assignment-row={row.task.id}
        open={() => open(row.task)}
      />
    );
  const asks = row.state === "question" || row.state === "decision";
  const waits = asks || row.state === "review";
  const [icon, tone] = LOOK[row.state] ?? [FileIcon, "quiet"];
  const date = row.date ? (
    <time dateTime={row.date}>
      {new Date(row.date).toLocaleDateString(locale, {
        month: "short",
        day: "numeric",
      })}
    </time>
  ) : null;
  let status: ReactNode;
  if (row.state === "working" && row.date)
    status = (
      <Strong>
        <time dateTime={row.date}>
          {copy.workingSince(
            new Date(row.date).toLocaleTimeString(locale, {
              timeStyle: "short",
            }),
          )}
        </time>
      </Strong>
    );
  else if (row.state === "due" && row.date)
    status = copy.due(
      new Date(row.date).toLocaleDateString(locale, {
        month: "short",
        day: "numeric",
      }),
    );
  else {
    const words =
      waits && !forYou
        ? name === null
          ? copy.waitingForOwner
          : asks
            ? copy.waitingFor(name)
            : texts.waitsReview(name)
        : copy.row[row.state === "due" ? "notStarted" : row.state];
    status = (
      <>
        {(waits && forYou) || row.state === "working" ? (
          <Strong>{words}</Strong>
        ) : (
          words
        )}
        {date && <> · {date}</>}
      </>
    );
  }
  return (
    <TaskRow
      title={row.title}
      line={giver && texts.givenBy(giver)}
      icon={icon}
      tone={asks && !forYou ? "quiet" : tone}
      status={status}
      selected={current}
      data-assignment-row={row.id}
      onClick={() => select(row.id)}
    />
  );
}
