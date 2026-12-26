import {
  commandWork,
  request,
  write,
  type listWork,
  type VisibleWorkSource,
  type WorkCommand,
  type WorkPageRequest,
  type WorkRecord,
} from "@/core/agent-instances/api";
import { getBackendBaseURL } from "@/core/config";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

import type { TaskRequest } from "./form";

/** `ceiling`: the owner may not start work. */
export type NextBlocked =
  | "question"
  | "answered"
  | "changes"
  | "working"
  | "synth_paused"
  | "ceiling";
/** A task a synth does at set times, as the lists show it. */
export interface SynthTask extends Pick<
  ScheduledTask,
  "schedule_type" | "schedule_spec" | "timezone" | "status" | "next_run_at"
> {
  id: string;
  name: string;
  /** Why its next time will start nothing as things stand now; null where it will, or there is none. */
  next_blocked: NextBlocked | null;
  synth: { id: string; name: string; status: string; owner_id: string | null };
  /** Whether others see the synth. */
  shared: boolean;
  /** False while it is its giver's alone; null where the synth is private. */
  open_to_everyone?: boolean | null;
  /** Why it is in the reader's hands; null where it is not. */
  mine?: "giver" | "account-off" | "account-deleted" | null;
  /** It runs again when the owner resumes it: the synth has a new one, or had none. */
  off: { reason: string; at: string; previous_owner: string | null } | null;
  withdrawn: { by: string | null; at: string | null } | null;
  /** How its newest piece of work stands, or why there is none; null before the first time. */
  state: string | null;
  last: TaskTime | null;
  /** When what `state` says was over, which can be long after that time came; null while it goes on or waits. */
  ended_at: string | null;
  /** For its owner, until they opened it. */
  new_result: boolean;
  /** What Attention names for this task; none before it came to something. */
  key: string | null;
  /** Its newest piece of work that was started. */
  work_id: string | null;
  /** Empty for everybody but its owner. */
  acts: (TaskAct | "change")[];
}
/** One of a person's tasks at set times, whoever does it. */
export type AnyTask = ScheduledTask | SynthTask;
export const isSynthTask = (task: AnyTask): task is SynthTask =>
  "synth" in task && !!task.synth;

/** With all that its form shows. */
export interface SynthTaskDetail extends SynthTask {
  /** Goes up with each change; a change names the one it was made from. */
  revision: number;
  objective: string;
  success_criteria: string;
  sources: VisibleWorkSource[];
  responsibility: string | null;
  /** Null is as the synth's brief says. */
  review_required: boolean | null;
  own_name: boolean;
  given_by: string | null;
  given_at: string;
  /** The newest piece of work, whole. */
  piece: WorkRecord | null;
}
/** What its owner can do with it as a whole; the server says which of them now. */
export type TaskAct = "run" | "pause" | "resume" | "withdraw";
export interface TaskTime {
  id: string;
  key: string;
  at: string;
  state: string;
  /** Why it could not start, as the server refused it. */
  detail: { code: string; file?: string; [more: string]: unknown } | null;
  /** The longest it was allowed to take, where that ended it. */
  limit_seconds: number | null;
  skipped: {
    reason: string;
    count: number;
    first_at: string;
    last_at: string;
    work_id: string | null;
    /** The day of the work that was still waiting; sent with the times before. */
    held_at?: string;
  } | null;
  /** Who started it, where that was not the schedule. */
  pressed_by: string | null;
  /** What was worked on; none where nothing began. */
  work_id: string | null;
  result: string | null;
}

/** What was made or changed with a filled in form. */
export type Given =
  | { kind: "own"; task: ScheduledTask }
  /** Work without a time, changed. */
  | { kind: "work"; work: WorkRecord }
  | { kind: "timed"; task: { id: string; instance_id: string } }
  | {
      kind: "start";
      work: WorkRecord;
      /** Why the work is there and was not started. */
      refused: {
        status: number;
        detail: unknown;
        reason: string | null;
      } | null;
    };

/** Sent again with the same `operation`, a request finds what it made before. */
export async function giveTask(
  request: TaskRequest,
  operation: string,
  signal?: AbortSignal,
): Promise<Given> {
  const root = `${getBackendBaseURL()}/api`;
  const send = <T>(path: string) =>
    write<T>(
      root + path,
      "POST",
      { ...request.body, operation_id: operation },
      signal,
    );
  switch (request.kind) {
    case "own":
      return { kind: "own", task: await send("/scheduled-tasks") };
    case "timed":
      return { kind: "timed", task: await send("/synth-tasks") };
    case "start":
      return {
        kind: "start",
        ...(await send<Omit<Extract<Given, { kind: "start" }>, "kind">>(
          `/agent-instances/${encodeURIComponent(request.instance)}/work/start`,
        )),
      };
    case "change-own":
      // It says how the task is to be, so that sending it twice changes nothing more.
      return {
        kind: "own",
        task: await write(
          `${root}/scheduled-tasks/${encodeURIComponent(request.task)}`,
          "PATCH",
          request.body,
          signal,
        ),
      };
    case "change-timed":
      return {
        kind: "timed",
        task: await write(
          base(request.task),
          "PATCH",
          { ...request.body, operation_id: operation },
          signal,
        ),
      };
    case "change-work":
      return {
        kind: "work",
        work: await commandWork(
          request.instance,
          request.work,
          { ...request.body, operation_id: operation } as WorkCommand,
          signal,
        ),
      };
  }
}

const base = (task: string) =>
  `${getBackendBaseURL()}/api/synth-tasks/${encodeURIComponent(task)}`;

export async function listTasksOf(instance: string, signal?: AbortSignal) {
  const url = `${getBackendBaseURL()}/api/agent-instances/${encodeURIComponent(instance)}/tasks?limit=1`;
  return (await request<{ tasks: SynthTask[] }>(url, { signal })).tasks;
}

/** All that a synth's owner is told of a closed task somebody else gave it. */
export interface OthersTask {
  id: string;
  /** Null for nobody known. */
  giver_id: string | null;
  given_at: string;
  state:
    | "working"
    | "stopping"
    | "starting"
    | "not-started"
    | "waiting"
    | "did-not-finish"
    | "not-resumed";
  /** Since when, or when it did not finish; null where nothing began. */
  at: string | null;
  /** Which work goes on or is being stopped, for stopping that and no other. */
  attempt: string | null;
}
export interface OthersStop {
  operation_id: string;
  attempt: string;
}
const othersOf = (instance: string) =>
  `${getBackendBaseURL()}/api/agent-instances/${encodeURIComponent(instance)}/others-tasks`;

export interface OthersPage {
  tasks: OthersTask[];
  next_cursor: string | null;
}

/** Newest first. Only the synth's owner may ask. */
export async function listOthersTasks(
  instance: string,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<OthersPage> {
  for (;;) {
    const query = cursor ? `?${new URLSearchParams({ cursor })}` : "";
    const page = await request<OthersPage>(othersOf(instance) + query, {
      signal,
    });
    cursor = page.next_cursor ?? null;
    // What was stopped is left out, so a page can be empty before the end.
    if (page.tasks.length || !cursor)
      return { tasks: page.tasks, next_cursor: cursor };
  }
}
export function stopOthersTask(
  instance: string,
  task: string,
  stop: OthersStop,
  signal?: AbortSignal,
) {
  return write<OthersTask>(
    `${othersOf(instance)}/${encodeURIComponent(task)}/stop`,
    "POST",
    stop,
    signal,
  );
}

/** A page of a synth's work without a time; the first one also has its tasks at set times. */
export function listAllOf(
  instance: string,
  { state, limit, cursor }: WorkPageRequest,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ state, limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  return request<
    Awaited<ReturnType<typeof listWork>> & { tasks?: SynthTask[] }
  >(
    `${getBackendBaseURL()}/api/agent-instances/${encodeURIComponent(instance)}/tasks?${params}`,
    { signal },
  );
}

/** Everything at set times: the person's own, and that of the synths they own. */
export async function listScheduled(signal?: AbortSignal) {
  const url = `${getBackendBaseURL()}/api/tasks/scheduled`;
  return (await request<{ tasks: AnyTask[] }>(url, { signal })).tasks;
}

export function getSynthTask(task: string, signal?: AbortSignal) {
  return request<SynthTaskDetail>(base(task), { signal });
}

/** Twenty of the times before the newest work, or with `time` that one alone. */
export function listEarlier(
  task: string,
  only: { cursor?: string; time?: string },
  signal?: AbortSignal,
) {
  return request<{ times: TaskTime[]; next_cursor: string | null }>(
    `${base(task)}/earlier?${new URLSearchParams(only)}`,
    { signal },
  );
}

/** A time that made no piece of work, with its task. */
export async function getTime(
  taskId: string,
  time: string,
  signal?: AbortSignal,
) {
  const [task, { times }] = await Promise.all([
    request<SynthTask>(base(taskId), { signal }),
    listEarlier(taskId, { time }, signal),
  ]);
  return times[0] ? { task, time: times[0] } : null;
}

/** Sent again with the same `operation`, it does nothing a second time. */
export function actOnTask(
  task: string,
  act: TaskAct,
  operation: string,
  signal?: AbortSignal,
) {
  return write(
    `${base(task)}/${act}`,
    "POST",
    { operation_id: operation },
    signal,
  );
}

/** A task at set times, or work without one. */
export type SwitchOf = { task: string } | { instance: string; work: string };

const addressOf = (of: SwitchOf) =>
  "task" in of
    ? base(of.task)
    : `${getBackendBaseURL()}/api/agent-instances/${encodeURIComponent(of.instance)}/work/${encodeURIComponent(of.work)}`;

/** It says how the task is to be, so that sending it twice changes nothing more. */
export function turnSwitch(of: SwitchOf, open: boolean, signal?: AbortSignal) {
  return write(`${addressOf(of)}/open-to-everyone`, "PUT", { open }, signal);
}

export function markOpened(of: SwitchOf, key: string) {
  return write(`${addressOf(of)}/opened`, "POST", { key });
}
