"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import { synthURL } from "@/core/agent-instances/addresses";
import { dayText } from "@/core/agent-instances/dates";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import type { SynthTask, TaskTime } from "@/core/synth-tasks/api";
import { useOpened } from "@/core/synth-tasks/hooks";

/** A time of a task at which no work began, so that there is no assignment to show. */
export function TaskTimeNotice({
  task,
  time,
  narrow,
}: {
  task: SynthTask;
  time: TaskTime;
  narrow: boolean;
}) {
  const { user } = useAuth();
  const {
    locale,
    t: { attention: c },
  } = useI18n();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({ preventScroll: true }), [time.id]);
  useOpened(
    task.synth.owner_id === user?.id ? { task: task.id } : undefined,
    time.key,
  );
  const Heading = narrow ? "h1" : "h2";
  const day = dayText(time.at, locale, true);
  return (
    <article className="space-y-3 wrap-anywhere">
      <Heading
        ref={heading}
        tabIndex={-1}
        className="text-xl font-semibold outline-none"
      >
        {task.name}
      </Heading>
      <p className="text-sm">
        <Link
          className="control-target text-primary inline-flex items-center underline"
          href={synthURL(task.synth.id)}
        >
          {task.synth.name}
        </Link>
      </p>
      <p className="bg-destructive/10 rounded-xl p-4">
        {time.state === "synth_paused"
          ? c.pausedThen(day, task.synth.name)
          : c.notStarted(day)}
      </p>
    </article>
  );
}
