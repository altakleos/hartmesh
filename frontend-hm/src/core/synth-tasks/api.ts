import { request, write } from "@/core/agent-instances/api";
import { getBackendBaseURL } from "@/core/config";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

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
  const [task, { times }] = await Promise.all([
    request<SynthTask>(base(taskId), { signal }),
    request<{ times: TaskTime[] }>(`${base(taskId)}/earlier?limit=100`, {
      signal,
    }),
  ]);
  const found = times.find((row) => row.id === time);
  return found ? { task, time: found } : null;
}

export function markOpened(task: string, key: string) {
  return write(`${base(task)}/opened`, "POST", { key });
}
