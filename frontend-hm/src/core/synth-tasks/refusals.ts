import { InstanceApiError } from "@/core/agent-instances/api";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { GatewayApiError } from "@/core/api/errors";
import type { TaskFormTexts } from "@/core/i18n/locales/task-form";
import type { Translations } from "@/core/i18n/locales/types";

type Place = "who" | "when" | "files" | "conversation" | "save";
export type WhyRefused =
  | { at: Place; text: string; schedule?: undefined }
  /** One of the clock's own refusals, with its released sentences. */
  | { at: Place; text?: undefined; schedule: GatewayApiError };

const ABOUT_WHO = new Set([
  "agent-not-active",
  "lifecycle-pending",
  "not-owner",
  "ownerless",
  "synth-paused",
]);
/** A change that was made from an older state of the task. */
export const CHANGED = new Set(["task-changed", "work-changed"]);
const ABOUT_CONVERSATION = new Set([
  "reuse_thread_requires_thread",
  "thread_not_found",
]);
const ABOUT_TIME =
  /^(invalid_(schedule|schedule_type|timezone)|interval_too_.*|once_.*|end_at_.*|frequent_requires_limit)$/;

function coded(error: InstanceApiError) {
  const detail = error.extra.detail as
    | { code?: unknown; message?: unknown; params?: unknown }
    | string
    | undefined;
  if (typeof detail !== "object" || typeof detail?.code !== "string")
    return null;
  return new GatewayApiError(
    error.message,
    detail.code,
    typeof detail.message === "string" ? detail.message : "",
    (detail.params ?? {}) as Record<string, unknown>,
    error.status,
  );
}

/** Whether nothing was made for certain. Every other failure is asked again, word for word. */
export function isRefused(error: unknown): error is InstanceApiError {
  if (!(error instanceof InstanceApiError)) return false;
  if (error.status === 501 || coded(error)) return true;
  return (
    error.status >= 400 &&
    error.status < 500 &&
    ![408, 429].includes(error.status)
  );
}

/** `reader` is null for a task of the assistant. */
export function whyRefused(
  error: InstanceApiError,
  t: Translations,
  copy: TaskFormTexts,
  reader: RefusalReader | null,
  gone: boolean,
  /** The one file a refusal can be about, where the page knows it. */
  file = "",
): WhyRefused {
  if (reader && gone) return { at: "who", text: copy.gone(reader.name) };
  const { reason = "", extra, status } = error;
  const schedule =
    coded(error) ??
    (reason === "limit-reached"
      ? new GatewayApiError(error.message, "task_quota_exceeded", "", extra)
      : null);
  if (schedule)
    return {
      at: ABOUT_TIME.test(schedule.code)
        ? "when"
        : ABOUT_CONVERSATION.has(schedule.code)
          ? "conversation"
          : "save",
      schedule,
    };
  if (!reader)
    return {
      at: status === 501 ? "conversation" : "save",
      schedule: new GatewayApiError(error.message, "", "", {}, status),
    };
  if (reason === "source-missing" && typeof extra.file === "string")
    return { at: "files", text: copy.fileGone(extra.file) };
  if (CHANGED.has(reason)) return { at: "save", text: copy.changed };
  const text =
    reason === "unavailable" ? null : synthRefusal(t, reason, reader, { file });
  return {
    at: text && ABOUT_WHO.has(reason) ? "who" : "save",
    text: text ?? t.agentInstances.operationError,
  };
}
