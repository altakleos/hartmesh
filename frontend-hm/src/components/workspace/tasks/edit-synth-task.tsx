"use client";

import { useQuery } from "@tanstack/react-query";
import type { ComponentProps, ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { getSynth } from "@/core/agent-instances/synths";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { getSynthTask } from "@/core/synth-tasks/api";

import { TaskForm } from "./task-form";
import { useKept } from "./use-kept";

/** The form for a synth's task of which only the address is known. */
export function EditSynthTask({
  id,
  missing,
  ...form
}: {
  id: string;
  /** Stands there when the person has no such task. */
  missing: ReactNode;
} & Pick<ComponentProps<typeof TaskForm>, "cancel" | "backRef" | "onGiven">) {
  const { t, locale } = useI18n();
  const copy = scheduledTaskOverviewTranslations(locale);
  const { user } = useAuth();
  const found = useQuery({
    queryKey: ["synth-tasks", user?.id, "form", id],
    queryFn: ({ signal }) =>
      readAccessible(
        getSynthTask(id, signal).then(async (task) => ({
          task,
          synth: await getSynth(task.synth.id, signal),
        })),
      ),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const opened = useKept(id, found.data);
  if (opened)
    return (
      <TaskForm
        key={id}
        editing={{ kind: "timed", task: opened.task }}
        synth={opened.synth}
        missing={found.data === null}
        {...form}
      />
    );
  if (found.isPending)
    return (
      <p role="status" className="px-4 py-5">
        {t.common.loading}
      </p>
    );
  if (found.data === null) return missing;
  return (
    <div role="alert" className="grid justify-items-start gap-3 px-4 py-5">
      <p>{copy.loadFailed}</p>
      <Button variant="outline" onClick={() => void found.refetch()}>
        {copy.retry}
      </Button>
    </div>
  );
}
