"use client";

import { TriangleAlertIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  ScheduledTaskScheduleInput,
  type ScheduleValue,
} from "@/components/workspace/scheduled-task-schedule-input";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { storedScheduleSpec } from "@/core/scheduled-tasks/cron";
import {
  useCreateScheduledTask,
  useUpdateScheduledTask,
} from "@/core/scheduled-tasks/hooks";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

export function ScheduledTaskForm({
  editing,
  source,
  conversation,
  limit,
  onSaved,
}: {
  editing: ScheduledTask | null;
  source: ScheduledTask | null;
  conversation: string | null;
  limit: string | null;
  onSaved: (task: ScheduledTask) => void;
}) {
  const { t, locale } = useI18n();
  const copy = t.scheduledTasks;
  const task = editing ?? source;
  const created = useCreateScheduledTask();
  const updated = useUpdateScheduledTask(editing?.id ?? "");
  const [mode, setMode] = useState(
    task?.context_mode ??
      (conversation ? "reuse_thread" : "fresh_thread_per_run"),
  );
  const [target, setTarget] = useState(task?.thread_id ?? conversation ?? "");
  const [title, setTitle] = useState(
    editing?.title ??
      (source
        ? scheduledTaskOverviewTranslations(locale).copyTitle(source.title)
        : ""),
  );
  const [prompt, setPrompt] = useState(task?.prompt ?? "");
  const [error, setError] = useState<string | null>(null);
  const [schedule, setSchedule] = useState<ScheduleValue>(
    task && task.schedule_type !== "interval"
      ? {
          schedule_type: task.schedule_type,
          schedule_spec: storedScheduleSpec(task),
          timezone: task.timezone,
        }
      : {
          schedule_type: "cron",
          schedule_spec: { cron: "0 9 * * *" },
          timezone: task?.timezone ?? "",
        },
  );
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);
  const retainedInterval = editing?.schedule_type === "interval";
  const hasSchedule =
    retainedInterval ||
    Boolean(schedule.schedule_spec.run_at) ||
    Boolean(schedule.schedule_spec.cron);

  function save() {
    if (
      !title ||
      !prompt ||
      !hasSchedule ||
      (!editing && mode === "reuse_thread" && !target)
    ) {
      setError(copy.create.fillRequired);
      return;
    }
    setError(null);
    if (editing) {
      updated.mutate(
        {
          title,
          prompt,
          ...(!retainedInterval && {
            schedule_spec: schedule.schedule_spec,
            timezone: schedule.timezone || "UTC",
          }),
        },
        { onSuccess: onSaved },
      );
    } else {
      created.mutate(
        {
          title,
          prompt,
          context_mode: mode,
          thread_id: mode === "reuse_thread" ? target : null,
          schedule_type: schedule.schedule_type,
          schedule_spec: schedule.schedule_spec,
          timezone: schedule.timezone || "UTC",
        },
        { onSuccess: onSaved },
      );
    }
  }

  return (
    <div
      className="grid gap-2 rounded-lg border p-4"
      data-testid={
        editing ? "scheduled-task-edit-form" : "scheduled-task-create-form"
      }
    >
      <h1 ref={heading} tabIndex={-1} className="font-semibold">
        {editing ? copy.actions.edit : copy.create.title}
      </h1>
      {!editing && (
        <>
          <div className="flex flex-wrap gap-2">
            <Button
              variant={mode === "fresh_thread_per_run" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("fresh_thread_per_run")}
            >
              {copy.context.fresh}
            </Button>
            <Button
              variant={mode === "reuse_thread" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("reuse_thread")}
            >
              {copy.context.reuse}
            </Button>
          </div>
          {mode === "reuse_thread" && (
            <>
              <Input
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                placeholder={copy.context.threadIdPlaceholder}
              />
              <Alert className="border-warn bg-warn-bg">
                <TriangleAlertIcon className="text-warn" />
                <AlertTitle>{copy.context.reuseNoticeTitle}</AlertTitle>
                <AlertDescription>
                  {copy.context.reuseNoticeDescription}
                </AlertDescription>
              </Alert>
            </>
          )}
        </>
      )}
      <Input
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        placeholder={
          editing ? copy.edit.titlePlaceholder : copy.create.taskTitle
        }
      />
      <Textarea
        rows={4}
        value={prompt}
        onChange={(event) => setPrompt(event.target.value)}
        placeholder={editing ? copy.edit.promptPlaceholder : copy.create.prompt}
      />
      {!retainedInterval && (
        <ScheduledTaskScheduleInput
          initial={schedule}
          onChange={setSchedule}
          scheduleTypeLocked={Boolean(editing)}
        />
      )}
      {error && (
        <p className="text-bad text-sm" role="alert">
          {error}
        </p>
      )}
      {limit && !editing && (
        <p id="schedule-create-limit" className="text-muted-foreground text-sm">
          {limit}
        </p>
      )}
      <Button
        onClick={save}
        disabled={
          !hasSchedule ||
          (editing
            ? updated.isPending
            : Boolean(limit) ||
              !title ||
              !prompt ||
              (mode === "reuse_thread" && !target) ||
              created.isPending)
        }
        aria-describedby={
          limit && !editing ? "schedule-create-limit" : undefined
        }
      >
        {editing ? copy.edit.submit : copy.create.submit}
      </Button>
    </div>
  );
}
