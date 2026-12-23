import type {
  AttentionEntry,
  QuestionEntry,
  TaskEntry,
} from "@/core/attention/entries";
import type { SynthTask } from "@/core/synth-tasks/api";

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

export function synthTask(overrides: Partial<SynthTask> = {}): SynthTask {
  return {
    id: "count",
    name: "Count the shelves",
    synth: {
      id: SYNTH,
      name: "Stock keeper",
      status: "active",
      owner_id: "toni",
    },
    schedule_type: "cron",
    withdrawn: null,
    key: "e".repeat(32),
    work_id: "c".repeat(32),
    ...overrides,
  };
}

/** As the server puts them: the newest first. */
export const newestFirst = (entries: AttentionEntry[]) =>
  [...entries].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
