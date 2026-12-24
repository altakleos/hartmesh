import { request, write, type WorkRecord } from "@/core/agent-instances/api";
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
export interface TaskTime {
  id: string;
  key: string;
  at: string;
  state: string;
}

/** What was made of a filled in form. */
export type Given =
  | { kind: "own"; task: ScheduledTask }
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
  }
}

const base = (task: string) =>
  `${getBackendBaseURL()}/api/synth-tasks/${encodeURIComponent(task)}`;

export async function listTasksOf(instance: string, signal?: AbortSignal) {
  const url = `${getBackendBaseURL()}/api/agent-instances/${encodeURIComponent(instance)}/tasks?limit=1`;
  return (await request<{ tasks: SynthTask[] }>(url, { signal })).tasks;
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
