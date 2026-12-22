import { useQuery } from "@tanstack/react-query";
import { ClockIcon } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import { taskTimeFormat } from "@/components/workspace/scheduled-task-list";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import type { ModelFailure } from "@/core/messages/model-failure";
import { fetchScheduledTaskRuns } from "@/core/scheduled-tasks/api";
import { explainFailure } from "@/core/scheduled-tasks/failure";
import {
  taskAddress,
  type ScheduledOrigin,
} from "@/core/scheduled-tasks/origin";

export function ScheduledMessage({
  origin,
  failure,
}: {
  origin: ScheduledOrigin;
  failure?: ModelFailure;
}) {
  const { t, locale } = useI18n();
  const label = useId();
  const copy = t.chatHeader;
  const overview = scheduledTaskOverviewTranslations(locale);
  const { when } = taskTimeFormat(origin, locale, overview);
  const time = when(origin.scheduled_for);
  const history = useQuery({
    queryKey: ["scheduled-tasks", "conversation-runs", origin.task_id],
    queryFn: () => fetchScheduledTaskRuns(origin.task_id, 20, 0),
    // A new launch can arrive after the shared page stopped polling.
    // Check once on mount if it is missing. Older runs outside that page
    // must not keep the conversation polling.
    refetchOnMount: ({ state }) =>
      state.data?.some((row) => row.id === origin.task_run_id)
        ? false
        : "always",
    refetchInterval: ({ state }) => {
      // A failed refresh can retain the previous running row.
      if (state.status === "error") return false;
      const current = state.data?.find((row) => row.id === origin.task_run_id);
      return current &&
        ["queued", "launching", "running"].includes(current.status)
        ? 15_000
        : false;
    },
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const run = history.data
    ?.slice(0, 20)
    .find((row) => row.id === origin.task_run_id);
  const why = failure
    ? failure.kind === "not_accepted"
      ? t.chatModels.notAccepted(failure.model)
      : t.chatModels.scheduledFailure
    : run &&
        (["failed", "interrupted", "skipped"].includes(run.status) ||
          (run.status === "unmet" && run.error === "model_stream_interrupted"))
      ? explainFailure(run.error, overview, t, undefined, locale).sentence
      : "";
  return (
    <div
      role="group"
      aria-labelledby={label}
      className="w-full min-w-0 wrap-anywhere"
    >
      <div data-theme-part="card" className="bg-card rounded-xl border p-4">
        <div className="flex items-start gap-2 font-semibold">
          <ClockIcon
            aria-hidden
            className="text-primary mt-1 size-4 shrink-0"
          />
          <span id={label}>{copy.taskOrigin(origin.task_title)}</span>
        </div>
        <div className="text-muted-foreground flex flex-wrap items-center gap-x-2 text-sm">
          <span>
            {origin.trigger === "manual"
              ? copy.manualTime(time)
              : copy.scheduledTime(time)}
          </span>
          <Link
            className="control-target text-primary inline-flex min-h-11 items-center font-medium underline"
            href={taskAddress(origin.task_id)}
          >
            {copy.openTask}
          </Link>
        </div>
        <p className="border-t pt-3 whitespace-pre-wrap">
          {origin.instructions}
        </p>
      </div>
      <div role="status">
        {why && <p className="mt-2 text-sm">{copy.taskFailed(why)}</p>}
      </div>
    </div>
  );
}
