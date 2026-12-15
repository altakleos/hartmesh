import type { Message } from "@langchain/langgraph-sdk";

export type ScheduledOrigin = {
  task_id: string;
  task_run_id: string;
  task_title: string;
  trigger: "scheduled" | "manual";
  scheduled_for: string;
  timezone: string;
  instructions: string;
};

function isOrigin(value: unknown): value is ScheduledOrigin {
  if (!value || typeof value !== "object") return false;
  const fields = value as Record<string, unknown>;
  return (
    (fields.trigger === "scheduled" || fields.trigger === "manual") &&
    [
      "task_id",
      "task_run_id",
      "task_title",
      "scheduled_for",
      "timezone",
      "instructions",
    ].every((key) => typeof fields[key] === "string") &&
    Number.isFinite(Date.parse(String(fields.scheduled_for)))
  );
}

export function scheduledOrigin(message: Message) {
  const value: unknown =
    message.type === "human"
      ? message.additional_kwargs?.deerflow_scheduled_origin
      : undefined;
  return isOrigin(value) ? value : undefined;
}
export function startingTask(
  metadata: Record<string, unknown> | undefined | null,
  messages: Message[],
) {
  const marker = metadata?.deerflow_origin;
  if (
    !marker ||
    typeof marker !== "object" ||
    !("kind" in marker) ||
    marker.kind !== "schedule"
  )
    return;
  for (const message of messages) {
    const origin = scheduledOrigin(message);
    if (origin) return origin.task_id;
  }
}
export function taskAddress(id: string) {
  return "/workspace/scheduled-tasks?task=" + encodeURIComponent(id);
}
