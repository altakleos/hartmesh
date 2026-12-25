"use client";

import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { useFeatures } from "@/core/features";
import { selectSynthTasks } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { firstName } from "@/core/people/accounts";
import { listTasksOf } from "@/core/synth-tasks/api";
import { isPast } from "@/core/tasks/state";

/**
 * What pausing a synth means for its scheduled tasks, or handing it to the
 * person `to` names; nothing where it has none.
 */
export function WhatItMeans({ synth, to }: { synth: string; to?: string }) {
  const { user } = useAuth();
  const { locale } = useI18n();
  const texts = taskListsTranslations(locale);
  const open = useFeatures(selectSynthTasks).data === true;
  const tasks = useQuery({
    queryKey: ["synth-tasks", user?.id, synth, "to-come"],
    queryFn: ({ signal }) => listTasksOf(synth, signal),
    enabled: open,
    retry: false,
    staleTime: 0,
  });
  const count =
    tasks.data?.filter(
      (task) =>
        !task.withdrawn &&
        !isPast(task) &&
        // One that stands still already is not stopped by a pause.
        (to !== undefined || (!task.off && task.status !== "paused")),
    ).length ?? 0;
  if (!count) return null;
  return (
    <p>
      {to === undefined
        ? texts.withPause(count)
        : texts.withHandOver(count, firstName({ name: to, email: to }))}
    </p>
  );
}
