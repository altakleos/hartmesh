import { GatewayApiError, throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL, getLangGraphBaseURL } from "@/core/config";
import type { AgentThread } from "@/core/threads/types";

import type {
  ScheduledTask,
  ScheduledTaskNotice,
  ScheduledTaskRun,
  SchedulerState,
} from "./types";

function scheduledTasksUrl(path: string): string {
  return `${getBackendBaseURL()}/api/scheduled-tasks${path}`;
}

// Only a missing destination warrants telling the owner to edit a task.
// Use one read, without the chat client's retries or its shared 403/404 cache.
export async function fetchTaskDestination(
  threadId: string,
  signal: AbortSignal,
): Promise<AgentThread | null> {
  const base = getLangGraphBaseURL().replace(/\/$/, "");
  const response = await fetch(
    `${base}/threads/${encodeURIComponent(threadId)}`,
    { signal },
  );
  if (response.status === 404) return null;
  if (!response.ok)
    await throwGatewayApiError(response, "Could not load conversation");
  return response.json();
}

export async function fetchScheduledTasks(): Promise<ScheduledTask[]> {
  return readScheduledTasks();
}

export async function readScheduledTasks(
  signal?: AbortSignal,
): Promise<ScheduledTask[]> {
  const response = await fetch(
    scheduledTasksUrl(""),
    signal ? { signal } : undefined,
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load scheduled tasks: ${response.statusText}`,
    );
  }
  return response.json();
}

export async function fetchScheduledTaskNotices(
  signal: AbortSignal,
): Promise<ScheduledTaskNotice[]> {
  const response = await fetch(scheduledTasksUrl("/notices"), { signal });
  // Older Gateways do not offer notices during a rolling upgrade.
  if (response.status === 404) return [];
  if (!response.ok) await throwGatewayApiError(response, response.statusText);
  const notices: unknown = await response.json();
  if (!Array.isArray(notices)) {
    throw new Error("Invalid scheduled task notice response");
  }
  return notices;
}

export async function acknowledgeScheduledTaskNotice({
  task_id,
  id,
}: ScheduledTaskNotice): Promise<void> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(task_id)}/notice/read`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ notice_id: id }),
    },
  );
  if (!response.ok) await throwGatewayApiError(response, response.statusText);
}

export async function fetchSchedulerState(): Promise<SchedulerState> {
  const response = await fetch(`${getBackendBaseURL()}/api/scheduler`);
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load scheduler state: ${response.statusText}`,
    );
  }
  return response.json();
}

export async function fetchThreadScheduledTasks(
  threadId: string,
): Promise<ScheduledTask[]> {
  const response = await fetch(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/scheduled-tasks`,
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load thread scheduled tasks: ${response.statusText}`,
    );
  }
  return response.json();
}

export async function fetchScheduledTaskRuns(
  taskId: string,
  limit: number,
  offset: number,
): Promise<ScheduledTaskRun[]> {
  const response = await fetch(
    scheduledTasksUrl(
      `/${encodeURIComponent(taskId)}/runs?limit=${limit}&offset=${offset}`,
    ),
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load scheduled task runs: ${response.statusText}`,
    );
  }
  return response.json();
}

export type ScheduledTaskPayload = {
  context_mode: "fresh_thread_per_run" | "reuse_thread";
  thread_id?: string | null;
  title: string;
  prompt: string;
  schedule_type: ScheduledTask["schedule_type"];
  schedule_spec: Record<string, unknown>;
  timezone: string;
  /** Where a new task's words were copied from. */
  words_from?: { task_id: string; unaltered: "words"[] };
};

export async function previewSchedule(
  cron: string,
  timezone: string,
  signal: AbortSignal,
) {
  const response = await fetch(scheduledTasksUrl("/preview-cron"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cron, timezone, count: 3 }),
    signal,
  });
  if (!response.ok)
    await throwGatewayApiError(response, "Schedule preview unavailable");
  const data = (await response.json()) as { occurrences: { run_at: string }[] };
  return data.occurrences.map((item) => item.run_at);
}

export async function createScheduledTask(
  payload: ScheduledTaskPayload,
): Promise<ScheduledTask> {
  const response = await fetch(scheduledTasksUrl(""), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (response.status === 501)
    throw new GatewayApiError(
      "Schedule destination unavailable",
      "synth_conversation",
      "",
      {},
      response.status,
    );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to create scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}

export async function updateScheduledTask(
  taskId: string,
  payload: Partial<ScheduledTaskPayload>,
): Promise<ScheduledTask> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(taskId)}`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (response.status === 501)
    throw new GatewayApiError(
      "Schedule destination unavailable",
      "synth_conversation",
      "",
      {},
      response.status,
    );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to update scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}

export async function pauseScheduledTask(
  taskId: string,
): Promise<ScheduledTask> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(taskId)}/pause`),
    { method: "POST" },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to pause scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}

export async function resumeScheduledTask(
  taskId: string,
): Promise<ScheduledTask> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(taskId)}/resume`),
    { method: "POST" },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to resume scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}

export async function triggerScheduledTask(taskId: string): Promise<{
  id: string;
  triggered: boolean;
  outcome?: string;
  thread_id?: string | null;
}> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(taskId)}/trigger`),
    { method: "POST" },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to trigger scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}

export async function deleteScheduledTask(
  taskId: string,
): Promise<{ id: string; deleted: boolean }> {
  const response = await fetch(
    scheduledTasksUrl(`/${encodeURIComponent(taskId)}`),
    {
      method: "DELETE",
    },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to delete scheduled task: ${response.statusText}`,
      { preserveUncodedDetail: true },
    );
  }
  return response.json();
}
