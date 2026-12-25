import type {
  AttentionEntry,
  QuestionEntry,
  TaskEntry,
} from "@/core/attention/entries";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import type {
  SynthTask,
  SynthTaskDetail,
  TaskTime,
} from "@/core/synth-tasks/api";

import { inputRequest } from "./attention";

export const SYNTH = "a".repeat(32);

export function questionEntry(
  overrides: Parameters<typeof inputRequest>[0] = {},
  task_id: string | null = null,
): QuestionEntry {
  const { sources, ...request } = inputRequest({
    instance_id: SYNTH,
    instance_name: "Stock keeper",
    work_id: "8".repeat(32),
    ...overrides,
  });
  void sources; // This list does not send them.
  return {
    kind: "request",
    key: request.id,
    at: request.updated_at,
    task_id,
    request,
  };
}

export function taskEntry(overrides: Partial<TaskEntry> = {}): TaskEntry {
  return {
    kind: "result",
    key: "e".repeat(32),
    at: "2026-12-14T08:20:00Z",
    task: { id: "count", name: "Count the shelves" },
    synth: { id: SYNTH, name: "Stock keeper" },
    time_id: "time-1",
    work_id: "c".repeat(32),
    state: "result",
    detail: null,
    result: "All 40 shelves are counted.",
    waits: true,
    ...overrides,
  };
}

export function taskTime(overrides: Partial<TaskTime> = {}): TaskTime {
  return {
    id: "time-1",
    key: "e".repeat(32),
    at: "2026-12-14T08:20:00Z",
    state: "result",
    detail: null,
    limit_seconds: null,
    skipped: null,
    pressed_by: null,
    work_id: "c".repeat(32),
    result: null,
    ...overrides,
  };
}

export function synthTask(overrides: Partial<SynthTask> = {}): SynthTask {
  return {
    id: "count",
    name: "Count the shelves",
    next_blocked: null,
    synth: {
      id: SYNTH,
      name: "Stock keeper",
      status: "active",
      owner_id: "toni",
    },
    shared: true,
    status: "enabled",
    schedule_type: "cron",
    schedule_spec: { cron: "0 8 * * 1" },
    timezone: "America/Denver",
    next_run_at: "2035-01-01T15:00:00Z",
    off: null,
    withdrawn: null,
    state: "result",
    last: null,
    ended_at: null,
    new_result: false,
    key: "e".repeat(32),
    work_id: "c".repeat(32),
    acts: ["change", "withdraw", "pause", "run"],
    ...overrides,
  };
}

/** As the server puts them: the newest first. */
export const newestFirst = (entries: AttentionEntry[]) =>
  [...entries].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));

/** One of the assistant's own, every Monday. */
export function ownTask(overrides: Partial<ScheduledTask> = {}): ScheduledTask {
  return {
    id: "count",
    thread_id: null,
    context_mode: "fresh_thread_per_run",
    title: "Count the shelves",
    prompt: "Count the shelves",
    done_when: null,
    own_name: false,
    schedule_type: "cron",
    schedule_spec: { cron: "0 8 * * 1" },
    timezone: "America/Denver",
    status: "enabled",
    next_run_at: "2035-01-01T15:00:00Z",
    last_run_at: null,
    last_run_id: null,
    last_thread_id: null,
    last_error: null,
    run_count: 0,
    created_at: "2026-12-01T08:00:00Z",
    updated_at: "2026-12-01T08:00:00Z",
    ...overrides,
  };
}

export function synthTaskDetail(
  overrides: Partial<SynthTaskDetail> = {},
): SynthTaskDetail {
  return {
    ...synthTask(),
    revision: 4,
    objective: "Count the shelves",
    success_criteria: "",
    sources: [],
    responsibility: null,
    review_required: null,
    own_name: false,
    given_by: "toni",
    given_at: "2026-12-01T08:00:00Z",
    piece: null,
    ...overrides,
  };
}
