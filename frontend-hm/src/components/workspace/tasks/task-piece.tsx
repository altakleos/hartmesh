"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeftIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useLayoutEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import {
  WorkPanel,
  type AroundWork,
} from "@/components/workspace/instances/work-panel";
import { scheduleSentenceStart } from "@/components/workspace/scheduled-task-list";
import { synthURL } from "@/core/agent-instances/addresses";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { formatInterval } from "@/core/scheduled-tasks/presentation";
import {
  listEarlier,
  type SynthTaskDetail,
  type TaskTime,
} from "@/core/synth-tasks/api";
import { taskURL } from "@/core/tasks/state";

import { taskTimeFormat } from "./task-times";

const nothing = () => undefined;
const UNFINISHED = ["error", "time_limit", "no_report", "paused"] as const;

/** What was worked on at an earlier time, to read. */
export function TaskPiece({
  task,
  synth,
  time: id,
  from,
  history,
  canRead,
  back,
  showTask,
  leave,
}: {
  task: SynthTaskDetail;
  synth: SynthDetail;
  time: string;
  from?: string;
  history: boolean;
  canRead: boolean;
  back: () => void;
  showTask: () => void;
  /** It is no earlier time of the task, or nothing was worked on then. */
  leave: () => void;
}) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const page = taskPageTranslations(locale);
  const { user } = useAuth();
  const { when } = taskTimeFormat(task, locale, copy);
  const heading = useRef<HTMLHeadingElement>(null);
  const query = useQuery({
    queryKey: ["synth-tasks", user?.id, "earlier", task.id, id],
    queryFn: async ({ signal }) => {
      const found = await readAccessible(
        listEarlier(task.id, { time: id }, signal),
      );
      return found?.times[0] ?? null;
    },
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const time = query.data;
  const gone = query.isSuccess && !time?.work_id;
  const left = useRef(leave);
  useLayoutEffect(() => {
    left.current = leave;
  });
  useEffect(() => {
    if (gone) left.current();
  }, [gone]);
  const shown = !!time?.work_id && !history;
  useLayoutEffect(() => {
    if (shown) heading.current?.focus({ preventScroll: true });
  }, [shown]);

  if (query.isLoadingError)
    return <AssignmentRefresh retry={() => void query.refetch()} />;
  if (!time?.work_id) return <p role="status">{t.common.loading}</p>;
  const title = scheduleSentenceStart(when(time.at), locale);
  return (
    <>
      {history ? (
        <Button
          variant="ghost"
          className="hidden @min-[30rem]/tasks:min-[1024px]:inline-flex"
          onClick={back}
        >
          <ChevronLeftIcon aria-hidden />
          <span className="truncate">{title}</span>
        </Button>
      ) : (
        <div>
          <h2
            ref={heading}
            tabIndex={-1}
            className="text-xl font-semibold wrap-anywhere outline-none"
          >
            {title}
          </h2>
          <p className="text-muted-foreground mt-1.5 text-sm wrap-anywhere">
            <Link
              className="underline"
              href={taskURL(task.id, from)}
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                event.preventDefault();
                showTask();
              }}
            >
              {task.name}
            </Link>
            {" · "}
            <Link className="underline" href={synthURL(synth.id)}>
              {synth.name}
            </Link>
          </p>
        </div>
      )}
      <div>
        <WorkPanel
          key={time.work_id}
          attention={{
            href: taskURL(task.id, from, time.id),
            task: {
              ended: ending(
                time,
                page.didNotFinish(when(time.at)),
                formatInterval(time.limit_seconds, locale),
              ),
              repeats: true,
              withdrawn: false,
              edit: nothing,
              suggest: nothing,
            },
          }}
          instance={synth}
          canRead={canRead}
          canWrite={false}
          initialWork={time.work_id}
          view={history ? "history" : null}
          lifecyclePending={false}
        />
      </div>
    </>
  );
}

function ending(
  { state: ended }: TaskTime,
  lead: string,
  limit?: string,
): AroundWork["ended"] {
  const state = UNFINISHED.find((known) => known === ended);
  return state ? { state, lead, limit } : null;
}
