import { TriangleAlertIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { GatewayApiError } from "@/core/api/errors";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { scheduledTaskRefusal } from "@/core/scheduled-tasks/presentation";

export function Refusal({
  form = false,
  noticeRef,
  error,
  provider,
  administrator,
  retry,
}: {
  form?: boolean;
  noticeRef: React.RefObject<HTMLDivElement | null>;
  error: Error;
  provider: string | undefined;
  administrator: boolean;
  retry: () => void;
}) {
  const { locale, t } = useI18n();
  const { pageRefusal: copy, ...overview } =
    scheduledTaskOverviewTranslations(locale);
  const code = error instanceof GatewayApiError ? error.code : "";
  const params = error instanceof GatewayApiError ? error.params : {};
  const generic = () =>
    copy.other(t.pages.appName, provider ?? overview.advice.admin);
  const translated = scheduledTaskRefusal(
    error,
    t.scheduledTasks.refusals,
    locale,
  );
  const text = (() => {
    if (form && !(error instanceof GatewayApiError))
      return t.scheduledTasks.editor.offline(t.pages.appName);
    if (form && error instanceof GatewayApiError && error.status === 501)
      return t.scheduledTasks.editor.synth;
    switch (code) {
      case "limits_exhausted":
        return params.limit === "end_at"
          ? copy.endTime
          : typeof params.max_runs === "number"
            ? copy.times(params.max_runs)
            : generic();
      case "task_running":
      case "run_queued":
      case "task_changed":
      case "task_finished":
      case "scheduler_unavailable":
      case "trigger_failed":
        return copy[code];
      case "scheduler_not_running":
        return copy.unavailable(
          provider
            ? overview.schedulerCopy.askStart(provider)
            : overview.askAdmin,
        );
      case "task_quota_exceeded":
        return typeof params.limit === "number"
          ? form
            ? t.scheduledTasks.editor.quota(params.limit)
            : copy.quota(params.limit)
          : generic();
      default:
        return form &&
          translated &&
          translated.sentence !== t.scheduledTasks.refusals.generic
          ? translated.sentence
          : generic();
    }
  })();
  const detail =
    administrator &&
    !(form && error instanceof GatewayApiError && error.status === 501)
      ? translated?.detail
      : undefined;
  return (
    <div
      ref={noticeRef}
      tabIndex={-1}
      role="alert"
      className="border-bad/40 bg-bad-bg space-y-2 rounded-lg border p-3 wrap-anywhere"
    >
      <p>
        {form && (
          <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
        )}
        {text}
      </p>
      {detail && (
        <details>
          <summary className="control-target cursor-pointer py-2">
            {overview.showDetails}
          </summary>
          <p>{overview.detail(detail)}</p>
        </details>
      )}
      {code === "trigger_failed" && (
        <Button type="button" variant="outline" onClick={retry}>
          {overview.retry}
        </Button>
      )}
    </div>
  );
}
