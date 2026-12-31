"use client";

import { Clock3Icon } from "lucide-react";
import { useEffect, useState } from "react";

import { Shimmer } from "@/components/ai-elements/shimmer";
import { useI18n } from "@/core/i18n/hooks";
import { formatRunDuration } from "@/core/messages/run-duration";

export function RunActivity({
  startTime,
  label,
  notice,
  plain = false,
}: {
  startTime: number | null;
  label?: string | null;
  notice?: string | null;
  plain?: boolean;
}) {
  const { t } = useI18n();
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (startTime === null) {
      setElapsed(0);
      return;
    }

    const updateElapsed = () => {
      setElapsed(Math.max(0, Math.floor((Date.now() - startTime) / 1000)));
    };
    updateElapsed();
    const interval = setInterval(updateElapsed, 1000);
    return () => clearInterval(interval);
  }, [startTime]);

  if (plain || notice) {
    return (
      <div
        className="text-muted-foreground flex min-w-0 items-start gap-2 text-sm"
        data-testid="run-activity"
      >
        <span
          className="bg-primary mt-2 size-1.5 shrink-0 rounded-full"
          aria-hidden="true"
        />
        <span className="min-w-0 wrap-anywhere">
          <span role="status" aria-atomic="true">
            {notice ?? (label ? t.reply.workingStep(label) : t.reply.working)}
          </span>{" "}
          <span aria-hidden="true" className="whitespace-nowrap tabular-nums">
            {t.reply.elapsedSeconds(elapsed)}
          </span>
        </span>
      </div>
    );
  }

  const formatted = formatRunDuration(elapsed, t.runDuration);
  return (
    <div
      className="text-muted-foreground flex items-center gap-2 text-sm"
      data-testid="run-activity"
    >
      <Clock3Icon className="size-4" />
      <Shimmer duration={1}>{label ?? t.runDuration.working}</Shimmer>
      {formatted && <span aria-hidden="true">({formatted})</span>}
    </div>
  );
}

export function RunDuration({ durationSeconds }: { durationSeconds: number }) {
  const { t } = useI18n();
  const formatted = formatRunDuration(durationSeconds, t.runDuration);
  if (!formatted) {
    return null;
  }

  return (
    <div
      className="text-muted-foreground flex items-center gap-2 text-sm"
      data-testid="run-duration"
      title={t.runDuration.description}
    >
      <Clock3Icon className="size-4" />
      <span>{t.runDuration.completedIn(formatted)}</span>
    </div>
  );
}
