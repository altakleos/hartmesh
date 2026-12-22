import type { ScheduledTaskOverviewCopy } from "@/core/i18n/locales/scheduled-task-overview";
import type { Translations } from "@/core/i18n/locales/types";

import {
  formatInterval,
  scheduledOutcomeSentence,
  scheduledTaskErrorReason,
} from "./presentation";
export function explainFailure(
  error: string | null | undefined,
  copy: ScheduledTaskOverviewCopy,
  t: Translations,
  provider: string | undefined,
  locale: string,
) {
  const outcome = error && scheduledOutcomeSentence(error, t);
  if (outcome) return { sentence: outcome };
  const product = t.pages.appName;
  const reason = error ? scheduledTaskErrorReason(error) : undefined;
  const { advice, why } = copy;
  switch (reason) {
    case "restarted":
    case "lease_lost":
      return { sentence: why.restart(product), next: advice.runNow };
    case "interrupted":
    case "stopped_early":
      return { sentence: why.interrupted, next: advice.runNow };
    case "queue_timeout":
      return { sentence: why.queue_timeout, next: advice.runNow };
    case "paused_while_queued":
      return { sentence: why.paused_while_queued };
    case "sandbox_capacity_exceeded":
      return {
        sentence: why.sandbox_capacity_exceeded(product),
        next: advice.runNow,
      };
    case "loop_capped":
      return { sentence: why.loop_capped, next: advice.precise };
    case "token_capped":
      return { sentence: why.token_capped, next: advice.less };
    case "safety_capped":
      return { sentence: why.safety_capped(product), next: advice.check };
    case "model_stream_interrupted":
      return {
        sentence: copy.interruptedReply.reason,
        next: copy.interruptedReply.review,
        interrupted: true,
      };
    case "model_length_capped":
      return { sentence: why.model_length_capped, next: advice.shorter };
    case "subagent_limit_capped":
      return { sentence: why.subagent_limit_capped, next: advice.less };
    case "time_limit": {
      const match = error?.match(
        /^the task did not finish within (\d+) (hour|minute|second)s?;/,
      );
      if (match) {
        const size =
          match[2] === "hour" ? 3600 : match[2] === "minute" ? 60 : 1;
        const duration = formatInterval(Number(match[1]) * size, locale);
        if (duration)
          return { sentence: why.time_limit(duration), next: advice.less };
      }
      break;
    }
    case "end_reached":
    case "deleted_while_queued":
      return { sentence: "" };
  }
  if (
    error &&
    /^(?:(?:target |reuse |originating )?conversation|(?:target |reuse )?thread(?: [a-z0-9_-]+)?) (?:is missing|not found|no longer exists)$/i.test(
      error,
    )
  ) {
    return { sentence: why.conversation_gone, next: advice.editPlace };
  }
  return {
    sentence: why.unknown,
    next: advice.unknown(provider ?? advice.admin),
    detail: error,
  };
}
