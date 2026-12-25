import type { WorkEvent, WorkRecord } from "./api";

export type AttemptLabel =
  | NonNullable<WorkRecord["attempt"]>["status"]
  | "contained"
  | "notStarted"
  | "noResult";
export function workAttemptLabel(
  record: Pick<WorkRecord, "attempt" | "outcome">,
  stopReason?: string | null,
): AttemptLabel | null {
  const attempt = record.attempt;
  if (!attempt) return null;
  if (attempt.contained)
    return ["run-never-started", "start-failed"].includes(
      attempt.contained.reason,
    )
      ? "notStarted"
      : "contained";
  if (
    attempt.status === "starting" ||
    (attempt.status === "running" && attempt.workspace === "starting")
  )
    return "starting";
  if (
    attempt.status === "failed" &&
    stopReason &&
    [
      "busy",
      "run-limit",
      "restarting",
      "starting-elsewhere",
      "start-failed",
      "files-full",
      "storage-busy",
    ].includes(stopReason)
  )
    return "notStarted";
  if (attempt.status === "succeeded" && !record.outcome && !attempt.candidate)
    return "noResult";
  return attempt.status;
}

const rowAttemptState = {
  starting: "working",
  running: "working",
  stopping: "stopping",
  uncertain: "checking",
  succeeded: "notRunning",
  failed: "failed",
  cancelled: "stopped",
  contained: "interrupted",
  notStarted: "didNotStart",
  noResult: "noResult",
} as const satisfies Record<AttemptLabel, string>;

export type AssignmentRowState =
  | (typeof rowAttemptState)[AttemptLabel]
  | "answered"
  | "decided"
  | "changes"
  | "edited"
  | "reopened"
  | "question"
  | "decision"
  | "review"
  | "briefChanged"
  | "notStarted"
  | "due"
  | "done"
  | "withdrawn"
  | "withdrawnClosing";

export interface AssignmentRow {
  id: string;
  title: string;
  state: AssignmentRowState;
  date: string | null;
}

export function assignmentTitle(objective: string): string {
  const line = objective.trim().split(/\r?\n/, 1)[0] ?? "";
  const characters = Array.from(line);
  return characters.length > 120
    ? `${characters.slice(0, 120).join("")}…`
    : line;
}

const inFlight = new Set<AssignmentRowState>([
  "working",
  "stopping",
  "checking",
  "withdrawnClosing",
]);

function assignmentListState(
  record: WorkRecord,
): Pick<AssignmentRow, "state" | "date"> {
  const attempt = workAttemptLabel(
    record,
    record.attempt?.did_not_start ? "start-failed" : null,
  );
  const runState = attempt ? rowAttemptState[attempt] : null;
  const settled = record.attempt?.settled_at ?? null;
  if (record.status === "cancelled")
    return {
      state:
        runState && inFlight.has(runState) ? "withdrawnClosing" : "withdrawn",
      date:
        runState && inFlight.has(runState)
          ? null
          : (record.withdrawn_at ?? null),
    };
  if (record.status === "completed")
    return { state: "done", date: record.review?.accepted_at ?? settled };
  if (record.status === "blocked" && !record.question?.answered_at)
    return {
      state:
        (record.question?.purpose ?? record.blocker?.kind) === "decision"
          ? "decision"
          : "question",
      date: record.question?.asked_at ?? null,
    };
  if (record.status === "submitted") return { state: "review", date: settled };
  if (runState && inFlight.has(runState))
    return {
      state: runState,
      date:
        runState === "working" ? (record.attempt?.started_at ?? null) : null,
    };
  if (record.status === "blocked" && record.question?.answered_at)
    return { state: "answered", date: record.question.answered_at };
  if (record.needs_mandate_reconciliation)
    return { state: "briefChanged", date: null };
  if (record.last_action) {
    const actions = {
      edit: "edited",
      changes_requested: "changes",
      reopen: "reopened",
      decide: "decided",
    } as const;
    return { state: actions[record.last_action], date: null };
  }
  if (runState)
    return {
      state: runState,
      date: runState === "notRunning" ? null : settled,
    };
  return record.due_at
    ? { state: "due", date: record.due_at }
    : { state: "notStarted", date: record.created_at };
}

export function openRowRank(row: AssignmentRow): number {
  if (inFlight.has(row.state)) return 0;
  return row.state === "notStarted" || row.state === "due" ? 2 : 1;
}

/**
 * Whom to name as the one a task waits for; null only where its synth has no
 * owner either. A giver without access has it back once they have that again.
 */
export function holderOf(
  record: Pick<WorkRecord, "holder_id" | "giver_id">,
  owned: boolean,
): string | null {
  const { holder_id: holder, giver_id: giver } = record;
  return holder ?? (holder === undefined || owned ? (giver ?? null) : null);
}

export function groupAssignments(
  records: readonly WorkRecord[],
  ordered = false,
) {
  const waiting: AssignmentRow[] = [];
  const open: AssignmentRow[] = [];
  const done: { row: AssignmentRow; sortTime: string }[] = [];
  for (const record of records) {
    const row = {
      id: record.id,
      title: assignmentTitle(record.objective),
      ...assignmentListState(record),
    };
    if (
      row.state === "question" ||
      row.state === "decision" ||
      row.state === "review"
    )
      waiting.push(row);
    else if (row.state === "done" || row.state === "withdrawn")
      done.push({ row, sortTime: row.date ?? record.updated_at });
    else open.push(row);
  }
  // A resumed assignment may be older than the other work in this group.
  const started = (row: AssignmentRow) =>
    row.state === "working" && row.date ? Date.parse(row.date) : 0;
  open.sort(
    (left, right) =>
      openRowRank(left) - openRowRank(right) || started(right) - started(left),
  );
  if (!ordered)
    done.sort(
      (left, right) => Date.parse(right.sortTime) - Date.parse(left.sortTime),
    );
  return { waiting, open, done: done.map(({ row }) => row) };
}

export type StopCause =
  | { kind: "plain" | "service" }
  | { kind: "stop" | "edit" | "cancel"; actor: string; at: string };
export function workStopCause(
  attempt: string,
  events: readonly Pick<
    WorkEvent,
    "action" | "actor_id" | "created_at" | "report"
  >[],
): StopCause {
  const activation = events.findIndex((event) => event.action === "activate");
  const settlement = events.findIndex(
    (event) =>
      event.action === "attempt_settled" &&
      event.report?.attempt_id === attempt,
  );
  if (activation < 0 || settlement < 0 || settlement >= activation)
    return { kind: "plain" };
  for (let index = activation - 1; index > settlement; index--) {
    const event = events[index]!;
    if (
      event.action === "stop" ||
      event.action === "edit" ||
      event.action === "cancel"
    )
      return {
        kind: event.action,
        actor: event.actor_id,
        at: event.created_at,
      };
  }
  return { kind: "service" };
}
export function workActivationBlock(state: {
  pending: boolean;
  status: string;
  execution: boolean;
  busy: boolean;
  reconcile: boolean;
  capacity: { max: number; in_use: number } | null;
}): "pending" | "paused" | "execution" | "reconcile" | "capacity" | null {
  if (state.pending) return "pending";
  if (state.status !== "active") return "paused";
  if (!state.execution || state.busy) return "execution";
  if (state.reconcile) return "reconcile";
  if (state.capacity && state.capacity.in_use >= state.capacity.max)
    return "capacity";
  return null;
}
