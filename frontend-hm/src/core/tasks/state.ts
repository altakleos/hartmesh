import { synthURL } from "@/core/agent-instances/addresses";
import { taskGroups, taskState } from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import {
  isSynthTask,
  type AnyTask,
  type SynthTask,
} from "@/core/synth-tasks/api";

export type TaskStanding =
  | {
      kind:
        | "paused"
        | "off"
        | "synthPaused"
        | "working"
        | "waiting"
        | "question"
        | "answered"
        | "changes"
        | "edited"
        | "didNotFinish"
        | "failed"
        | "noResult"
        | "interrupted"
        | "stopped"
        | "review";
    }
  | { kind: "withdrawn" | "didNotRun" | "done"; at: string | null }
  | { kind: "next"; at: string | null; newResult: boolean };

// The owner has to do something before it goes on.
const WAITS = new Set(["question", "answered", "changes", "review"]);
const UNDER_WAY = new Set([...WAITS, "working", "waiting", "changed"]);
const NOT_RUN = new Set(["could_not_start", "waited_too_long", "synth_paused"]);
const FAILED = {
  error: "failed",
  time_limit: "failed",
  no_report: "noResult",
  paused: "interrupted",
} as const;

const isUnderWay = ({ state }: SynthTask) => !!state && UNDER_WAY.has(state);
/** Only once, and that time has come. */
const isPast = ({ schedule_type, status }: SynthTask) =>
  schedule_type === "once" && !["enabled", "paused"].includes(status);

/** What a synth's task says of itself, in a list as on its page: the first of these that is so. */
export function taskStanding(task: SynthTask): TaskStanding {
  const { state } = task;
  if (task.withdrawn) return { kind: "withdrawn", at: task.withdrawn.at };
  if (task.off) return { kind: "off" };
  if (task.status === "paused") return { kind: "paused" };
  const past = isPast(task);
  if (task.synth.status !== "active" && (!past || isUnderWay(task)))
    return { kind: "synthPaused" };
  switch (state) {
    case "working":
    case "waiting":
    case "question":
    case "answered":
    case "changes":
    case "stopped":
    case "review":
      return { kind: state };
    case "changed":
      return { kind: "edited" };
    case "error":
    case "time_limit":
    case "no_report":
    case "paused":
      return { kind: past ? FAILED[state] : "didNotFinish" };
  }
  if (past)
    return state === "result"
      ? { kind: "done", at: task.ended_at }
      : { kind: "didNotRun", at: task.last?.at ?? null };
  if (state && NOT_RUN.has(state)) return { kind: "didNotFinish" };
  return { kind: "next", at: task.next_run_at, newResult: task.new_result };
}

/** Also when there is no owner now. */
export function waitsForOwner({ state, withdrawn }: SynthTask) {
  return !withdrawn && !!state && WAITS.has(state);
}

/** When what is over came to its end. */
export const taskEnd = ({ withdrawn, ended_at }: SynthTask) =>
  Date.parse(withdrawn?.at ?? ended_at ?? "") || 0;

/** Where its row leads: to its newest piece of work, and before the first one to what it says. */
export const taskURL = ({ id, synth, work_id }: SynthTask) =>
  work_id
    ? synthURL(synth.id, { tab: "work", work: work_id })
    : `/workspace/scheduled-tasks?${new URLSearchParams({ task: id, edit: "1" })}`;

const soonest = (one: AnyTask, other: AnyTask) =>
  (one.next_run_at ?? "\uffff").localeCompare(other.next_run_at ?? "\uffff");

/** Everything a person has at set times: the assistant's tasks and those of the synths they own. */
export function groupScheduled(tasks: AnyTask[]) {
  const own = taskGroups(
    tasks.filter((task): task is ScheduledTask => !isSynthTask(task)),
  );
  const groups = {
    active: [...own.active] as AnyTask[],
    paused: [...own.paused] as AnyTask[],
    finished: [...own.finished] as AnyTask[],
  };
  for (const task of tasks.filter(isSynthTask)) {
    if (task.withdrawn) groups.finished.push(task);
    else if (task.off || task.status === "paused") groups.paused.push(task);
    else if (isPast(task) && !isUnderWay(task)) groups.finished.push(task);
    else groups.active.push(task);
  }
  const asks = (task: AnyTask) =>
    Number(isSynthTask(task) && task.state === "question");
  groups.active.sort(
    (one, other) => asks(other) - asks(one) || soonest(one, other),
  );
  // What did not stop by the person's own hand is to be seen first.
  const byItself = (task: AnyTask) =>
    Number(
      isSynthTask(task)
        ? !!task.off
        : ["goalPause", "schedulePause"].includes(taskState(task)),
    );
  groups.paused.sort((one, other) => byItself(other) - byItself(one));
  const ended = (task: AnyTask) =>
    isSynthTask(task)
      ? taskEnd(task)
      : Date.parse(task.last_run_at ?? task.updated_at) || 0;
  groups.finished.sort((one, other) => ended(other) - ended(one));
  return groups;
}

/** A synth's tasks at set times among its others. One that comes again and again is there once. */
export function groupTimed(tasks: SynthTask[]) {
  const groups = {
    waiting: [] as SynthTask[],
    scheduled: [] as SynthTask[],
    open: [] as SynthTask[],
    done: [] as SynthTask[],
  };
  for (const task of tasks) {
    const { kind } = taskStanding(task);
    if (waitsForOwner(task)) groups.waiting.push(task);
    else if (kind === "withdrawn" || kind === "done") groups.done.push(task);
    else if (isPast(task)) groups.open.push(task);
    else groups.scheduled.push(task);
  }
  groups.scheduled.sort(soonest);
  return groups;
}
