import { GatewayApiError } from "@/core/api/errors";
import type { Translations } from "@/core/i18n/locales/types";

import { utcToZonedLocalInput } from "./cron";
import type { ScheduledTaskNotice } from "./types";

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
  ["model_stream_interrupted", "model_stream_interrupted"],
  [
    "the model's reply was interrupted before its tool calls could run, so the task stopped before it finished",
    "model_stream_interrupted",
  ],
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

export function scheduledTaskErrorReason(error: string) {
  return (
    errorReasons.get(error) ??
    errorPrefixes.find(([prefix]) => error.startsWith(prefix))?.[1]
  );
}

export function scheduledModelError(
  error: string,
  copy: Translations["chatModels"],
) {
  if (error === "model unavailable during task") return copy.scheduledFailure;
  const prefix = "task message rejected by: ";
  if (!error.startsWith(prefix)) return;
  const name = error.slice(prefix.length);
  return name ? copy.notAccepted(name) : copy.scheduledFailure;
}

// Errors that carry a value: the contract's `web_outcome_error_templates`.
const errorTemplates = [
  [
    /^(.+) asks a person to approve this, and nobody was there to answer, so it was not done\.$/,
    "service_asked_nobody",
  ],
] as const;

export function scheduledOutcomeSentence(error: string, t: Translations) {
  const model = scheduledModelError(error, t.chatModels);
  if (model) return model;
  const copy = t.scheduledTasks.outcome;
  for (const [pattern, key] of errorTemplates) {
    const vendor = pattern.exec(error)?.[1];
    const template = copy.errors[key];
    if (vendor && template) return template.replace("{vendor}", () => vendor);
  }
}

export function scheduledTaskError(error: string, t: Translations) {
  const copy = t.scheduledTasks.outcome;
  const reason = scheduledTaskErrorReason(error);
  const sentence =
    scheduledOutcomeSentence(error, t) ??
    (reason ? copy.errors[reason] : undefined);
  return sentence
    ? { sentence, detail: undefined }
    : { sentence: copy.unknownFailure, detail: error };
}

export function formatInterval(seconds: unknown, locale: string) {
  if (
    typeof seconds !== "number" ||
    !Number.isSafeInteger(seconds) ||
    seconds < 0
  )
    return;
  const parts: string[] = [];
  for (const [unit, size] of [
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
    ["second", 1],
  ] as const) {
    if (seconds >= size) {
      parts.push(
        new Intl.NumberFormat(locale, {
          style: "unit",
          unit,
          unitDisplay: "long",
        }).format(Math.floor(seconds / size)),
      );
      seconds %= size;
    }
  }
  return parts.length
    ? new Intl.ListFormat(locale, { type: "unit" }).format(parts)
    : new Intl.NumberFormat(locale, {
        style: "unit",
        unit: "second",
        unitDisplay: "long",
      }).format(0);
}

const refusalsWithDetail = new Set([
  "invalid_request",
  "invalid_schedule",
  "trigger_failed",
]);

export function scheduledTaskRefusal(
  error: Error,
  strings: Translations["scheduledTasks"]["refusals"],
  locale: string,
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
  if (error.code === "limits_exhausted" && error.params.limit === "end_at") {
    return { sentence: strings.endTimeExhausted, detail: undefined };
  }
  const detail = error.detail || undefined;
  if (!Object.hasOwn(strings.messages, error.code)) {
    return { sentence: strings.generic, detail };
  }
  const number = (value: unknown) =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= 0
      ? new Intl.NumberFormat(locale).format(value)
      : undefined;
  const values: Record<string, () => string | undefined> = {
    minimumInterval: () => formatInterval(error.params.min_seconds, locale),
    maximumInterval: () => formatInterval(error.params.max_seconds, locale),
    characterLimit: () => number(error.params.max_chars),
    runsUsed: () => number(error.params.used),
    maximumRuns: () => number(error.params.max_runs),
  };
  const sentence = strings.messages[error.code]!.replace(
    /{([A-Za-z]+)}/g,
    (placeholder, key: string) => values[key]?.() ?? placeholder,
  );
  return {
    sentence: sentence.includes("{") ? strings.generic : sentence,
    detail: refusalsWithDetail.has(error.code) ? detail : undefined,
  };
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
  return `/workspace/scheduled-tasks?${new URLSearchParams({ task: taskId, notice_id: noticeId })}`;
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

function noticeDateParts(value: Date, timezone: string) {
  const localDay = utcToZonedLocalInput(value.toISOString(), timezone).slice(
    0,
    10,
  );
  return {
    year: localDay.slice(0, 4),
    day: Date.parse(`${localDay}T00:00:00Z`) / 86_400_000,
  };
}

function formatNoticeDate(
  value: string | null,
  timezone: string,
  locale: string,
  now: Date,
  copy: Translations["scheduledTasks"]["notice"],
) {
  const date = value ? new Date(value) : new Date(NaN);
  if (Number.isNaN(date.getTime())) return { day: "—", time: "—" };
  const deviceZone = new Intl.DateTimeFormat().resolvedOptions().timeZone;
  let taskTime: Intl.DateTimeFormat;
  try {
    taskTime = new Intl.DateTimeFormat(locale, {
      timeZone: timezone,
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    taskTime = new Intl.DateTimeFormat(locale, {
      timeZone: "UTC",
      hour: "numeric",
      minute: "2-digit",
    });
  }
  const timeZone = taskTime.resolvedOptions().timeZone;
  const localDay = noticeDateParts(date, timeZone);
  const today = noticeDateParts(now, timeZone);
  const difference = localDay.day - today.day;
  const day =
    Math.abs(difference) <= 1
      ? new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(
          difference,
          "day",
        )
      : new Intl.DateTimeFormat(locale, {
          timeZone,
          weekday: "long",
          month: "short",
          day: "numeric",
          year: localDay.year === today.year ? undefined : "numeric",
        }).format(date);
  const time = taskTime.format(date);
  return {
    day,
    time:
      timeZone === deviceZone
        ? time
        : copy.timeInZone(
            time,
            timeZone.split("/").at(-1)!.replaceAll("_", " "),
          ),
  };
}

function countPaused(notices: ScheduledTaskNotice[]) {
  return notices.filter((notice) => notice.pause).length;
}

export function scheduledTaskNoticeText(
  notices: ScheduledTaskNotice[],
  t: Translations,
  locale: string,
  now = new Date(),
) {
  const copy = t.scheduledTasks.notice;
  const first = notices[0];
  if (!first) return null;
  if (notices.length > 1) {
    const paused = countPaused(notices);
    const failed = notices.length - paused;
    return failed === 0
      ? copy.pausedTasks(paused)
      : paused === 0
        ? copy.failedTasks(failed)
        : copy.mixedTasks(notices.length, failed, paused);
  }
  const { title, pause, failures, timezone, last_failure_at } = first;
  const { day, time } = formatNoticeDate(
    pause?.at ?? last_failure_at,
    timezone,
    locale,
    now,
    copy,
  );
  if (pause) return copy.paused(t.pages.appName, title, day);
  return failures === 1
    ? copy.failed(title, day, time)
    : copy.failures(title, failures, day, time);
}

export function scheduledTaskNoticeMark(
  notices: ScheduledTaskNotice[],
  t: Translations,
) {
  const count = notices.length;
  if (!count) return undefined;
  const paused = countPaused(notices);
  const copy = t.scheduledTasks.notice;
  return {
    count,
    label:
      paused === count
        ? copy.pausedMark(count)
        : paused === 0
          ? copy.failedMark(count)
          : copy.mixedMark(count),
    alert: true,
  };
}
