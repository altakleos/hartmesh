import type { SynthTask } from "@/core/synth-tasks/api";

import { isPast, isUnderWay } from "./state";

export type TaskBox =
  | { kind: "withdrawn" | "off" | "paused" | "synthPaused" | "waiting" }
  | {
      kind: "skipped";
      at: string;
      because: "question" | "answered" | "changes" | "working";
    }
  | {
      kind: "didNotStart";
      at: string;
      why: "could_not_start" | "waited_too_long" | "synth_paused";
      once: boolean;
    }
  /** Not skipped yet, but its next time will be, if it still waits then. */
  | { kind: "holding"; because: "question" | "answered" | "changes" }
  /** Its owner may not start work. */
  | { kind: "notAllowed"; at: string }
  | { kind: "first"; at: string }
  | {
      kind: "next";
      at: string;
      last: { kind: "done" | "stopped"; at: string } | null;
    };

/**
 * The one thing the box above a task says: the first of these that is so. Null
 * where the newest piece of work has a box of its own that says it all.
 */
export function taskBox(task: SynthTask): TaskBox | null {
  const { state, last, next_run_at: at } = task;
  if (task.withdrawn) return { kind: "withdrawn" };
  if (task.off) return { kind: "off" };
  if (task.status === "paused") return { kind: "paused" };
  const past = isPast(task);
  if (task.synth.status !== "active" && (!past || isUnderWay(task)))
    return { kind: "synthPaused" };
  switch (state) {
    case "could_not_start":
    case "waited_too_long":
    case "synth_paused":
      if (last)
        return { kind: "didNotStart", at: last.at, why: state, once: past };
      break;
    case "waiting":
      return { kind: "waiting" };
    case "question":
    case "answered":
    case "changes":
    case "working":
      if (last?.state === "skipped")
        return { kind: "skipped", at: last.at, because: state };
      if (state === "working") return null;
      break;
    case "error":
    case "time_limit":
    case "no_report":
    case "paused":
      // A single time that failed and has a new date runs then, and not again.
      if (task.schedule_type !== "once") return null;
  }
  if (past || !at) return null;
  switch (task.next_blocked) {
    case "question":
    case "answered":
    case "changes":
      return { kind: "holding", because: task.next_blocked };
    case "ceiling":
      return { kind: "notAllowed", at };
  }
  if (!last) return { kind: "first", at };
  const ended = { result: "done", stopped: "stopped" } as const;
  return {
    kind: "next",
    at,
    last:
      last.state === "result" || last.state === "stopped"
        ? { kind: ended[last.state], at: last.at }
        : null,
  };
}
