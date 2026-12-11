"use client";

import { TriangleAlertIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { focusWorkspaceSkipDestination } from "@/components/workspace/workspace-skip-link";
import { useI18n } from "@/core/i18n/hooks";
import {
  useAcknowledgeScheduledTaskNotice,
  useScheduledTaskNotices,
} from "@/core/scheduled-tasks/hooks";
import {
  formatScheduledTimestamp,
  scheduledTaskNoticeHref,
} from "@/core/scheduled-tasks/presentation";

export function ScheduledTaskNotices() {
  const { t, locale } = useI18n();
  const { data: notices } = useScheduledTaskNotices();
  const acknowledge = useAcknowledgeScheduledTaskNotice();
  const copy = t.scheduledTasks.notice;
  const pathname = usePathname();
  const bannerRef = useRef<HTMLDivElement>(null);
  const [dismissed, setDismissed] = useState<{
    id: string;
    index: number;
    pathname: string;
  } | null>(null);

  useLayoutEffect(() => {
    if (!dismissed || notices?.some(({ id }) => id === dismissed.id)) return;
    setDismissed(null);
    if (dismissed.pathname !== pathname) return;
    const links = bannerRef.current?.querySelectorAll<HTMLAnchorElement>("a");
    if (links?.length) {
      links[Math.min(dismissed.index, links.length - 1)]?.focus();
    } else {
      focusWorkspaceSkipDestination(pathname);
    }
  }, [dismissed, notices, pathname]);

  return (
    <div
      ref={bannerRef}
      role="status"
      className="max-h-[min(12rem,35dvh)] shrink-0 overflow-y-auto"
      data-testid="scheduled-task-notices"
    >
      {notices?.map((notice, index) => {
        const { title, failures, last_failure_at: failedAt, pause } = notice;
        const formattedFailure = formatScheduledTimestamp(failedAt, locale);
        return (
          <div
            key={notice.task_id}
            className="bg-warn-bg text-foreground border-border flex flex-wrap items-center gap-x-4 gap-y-1 border-b px-3 py-1.5 text-sm md:px-6"
          >
            <div className="flex min-w-0 flex-[1_1_14rem] items-start gap-2">
              <TriangleAlertIcon
                aria-hidden
                className="text-warn mt-0.5 size-4 shrink-0"
              />
              <div className="min-w-0 break-words">
                {pause && (
                  <p>
                    {copy.paused(
                      title,
                      formatScheduledTimestamp(pause.at, locale),
                    )}{" "}
                    {t.scheduledTasks.outcome.errors[pause.reason]}
                  </p>
                )}
                {failures > 0 && (
                  <p>
                    {failures === 1
                      ? copy.failed(title, formattedFailure)
                      : copy.failures(title, failures, formattedFailure)}
                  </p>
                )}
              </div>
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <Button variant="ghost" size="sm" asChild>
                <Link href={scheduledTaskNoticeHref(notice.task_id, notice.id)}>
                  {copy.open}
                </Link>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={copy.dismissNamed(title)}
                disabled={
                  acknowledge.isPending &&
                  acknowledge.variables?.id === notice.id
                }
                onClick={async () => {
                  try {
                    await acknowledge.mutateAsync(notice);
                    setDismissed({ id: notice.id, index, pathname });
                  } catch {
                    // The acknowledgment hook announces the error.
                  }
                }}
              >
                {copy.dismiss}
              </Button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
