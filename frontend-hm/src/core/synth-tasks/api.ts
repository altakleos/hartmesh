import {
  commandWork,
  request,
  write,
  type VisibleWorkSource,
  type WorkCommand,
  type WorkRecord,
} from "@/core/agent-instances/api";
import { getBackendBaseURL } from "@/core/config";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

import type { TaskRequest } from "./form";

/** A task a synth does at set times, as far as the web reads it today. */
export interface SynthTask {
  id: string;
  name: string;
  synth: { id: string; name: string; status: string; owner_id: string | null };
  schedule_type: ScheduledTask["schedule_type"];
  withdrawn: { by: string | null; at: string | null } | null;
  /** What Attention names for this task; none before it came to something. */
  key: string | null;
  /** Its newest piece of work that was started. */
  work_id: string | null;
}
/** With all that its form shows. */
export interface SynthTaskDetail
  extends SynthTask, Pick<ScheduledTask, "schedule_spec" | "timezone"> {
  status: ScheduledTask["status"];
  /** Goes up with each change; a change names the one it was made from. */
  revision: number;
  objective: string;
  success_criteria: string;
  sources: VisibleWorkSource[];
  responsibility: string | null;
  /** Null is as the synth's brief says. */
  review_required: boolean | null;
  own_name: boolean;
}
export interface TaskTime {
  id: string;
  key: string;
  at: string;
  state: string;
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

export function getSynthTask(task: string, signal?: AbortSignal) {
  return request<SynthTaskDetail>(base(task), { signal });
}

/** A time that made no piece of work, with its task. */
export async function getTime(
  taskId: string,
  time: string,
  signal?: AbortSignal,
) {
  const only = new URLSearchParams({ time });
  const [task, { times }] = await Promise.all([
    request<SynthTask>(base(taskId), { signal }),
    request<{ times: TaskTime[] }>(`${base(taskId)}/earlier?${only}`, {
      signal,
    }),
  ]);
  return times[0] ? { task, time: times[0] } : null;
}

export function markOpened(task: string, key: string) {
  return write(`${base(task)}/opened`, "POST", { key });
}
