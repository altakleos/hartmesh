import { GatewayApiError } from "@/core/api/errors";
import type { Translations } from "@/core/i18n/locales/types";

const errorReasons = new Map([
  [
    "interrupted: gateway restarted before the run reached a terminal state",
    "restarted",
  ],
  [
    "interrupted: the owning gateway stopped renewing its run lease",
    "lease_lost",
  ],
  ["scheduled task queue wait timeout exceeded", "queue_timeout"],
  ["scheduled task was paused while queued", "paused_while_queued"],
  ["scheduled task was deleted while queued", "deleted_while_queued"],
  ["schedule end condition reached", "end_reached"],
  ["run was interrupted before completion", "interrupted"],
  ["paused after 3 unmet scheduled goal runs", "consecutive_unmet"],
  ["the task stopped before it finished", "stopped_early"],
  [
    "no sandbox was free when the task ran, so its tools did not run",
    "sandbox_capacity_exceeded",
  ],
  [
    "the task kept repeating the same action, so it was stopped before it finished",
    "loop_capped",
  ],
  [
    "the task used up the amount of text it is allowed, so it stopped before it finished",
    "token_capped",
  ],
  [
    "the model declined to go on, so the task stopped before it finished",
    "safety_capped",
  ],
  [
    "the model's answer was cut off at its length limit, so the task stopped before it finished",
    "model_length_capped",
  ],
  [
    "the task asked for more helpers than it is allowed, so the work they would have done was not done",
    "subagent_limit_capped",
  ],
]);

const errorPrefixes = [
  ["stopped by the agent in run ", "agent_stop"],
  ["schedule can no longer be computed: ", "schedule_invalid"],
  ["the task did not finish within ", "time_limit"],
] as const;

function scheduledTaskErrorReason(error: string) {
  return (
    errorReasons.get(error) ??
    errorPrefixes.find(([prefix]) => error.startsWith(prefix))?.[1]
  );
}

export function scheduledTaskError(error: string, t: Translations) {
  const copy = t.scheduledTasks.outcome;
  const reason = scheduledTaskErrorReason(error);
  const sentence = reason ? copy.errors[reason] : undefined;
  return sentence
    ? { sentence, detail: undefined }
    : { sentence: copy.unknownFailure, detail: error };
}

export function scheduledTaskRefusal(
  error: Error,
  strings: Translations["scheduledTasks"]["refusals"],
) {
  if (!(error instanceof GatewayApiError)) return null;
  if (error.code === "task_quota_exceeded") {
    const limit = error.params.limit;
    return {
      sentence:
        typeof limit === "number"
          ? strings.quota(limit)
          : strings.quotaWithoutLimit,
      detail: undefined,
    };
  }
  const timeCopy = strings.times[error.code as keyof typeof strings.times];
  return Object.hasOwn(strings.times, error.code) && timeCopy
    ? { sentence: timeCopy, detail: undefined }
    : { sentence: strings.generic, detail: error.detail };
}

export function scheduledTaskAutoPauseReason(
  error: string | null,
  t: Translations,
) {
  if (!error) return null;
  const reason = scheduledTaskErrorReason(error);
  return reason === "consecutive_unmet" || reason === "schedule_invalid"
    ? t.scheduledTasks.outcome.errors[reason]
    : null;
}

export function scheduledTaskNoticeHref(
  taskId: string,
  noticeId: string,
): string {
  return `/workspace/scheduled-tasks?${new URLSearchParams({ task_id: taskId, notice_id: noticeId })}`;
}

export function formatScheduledTimestamp(
  value: string | null,
  locale: string,
): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(locale, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}
