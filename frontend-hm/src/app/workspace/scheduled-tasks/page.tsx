"use client";

import { CopyIcon, TriangleAlertIcon } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useScheduledTaskListHeading } from "@/components/workspace/scheduled-task-notices";
import {
  ScheduledTaskScheduleInput,
  type ScheduleValue,
} from "@/components/workspace/scheduled-task-schedule-input";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import {
  useDeveloperSurfacesVisible,
  useDocumentTitle,
  useFeatures,
} from "@/core/features";
import { selectScheduledTaskLimit } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { storedScheduleSpec } from "@/core/scheduled-tasks/cron";
import {
  useAcknowledgeScheduledTaskNotice,
  useCreateScheduledTask,
  useUpdateScheduledTask,
  useDeleteScheduledTask,
  usePauseScheduledTask,
  useResumeScheduledTask,
  useScheduledTaskRuns,
  useScheduledTaskNotices,
  useScheduledTasks,
  useSchedulerState,
  useTriggerScheduledTask,
  useThreadScheduledTasks,
} from "@/core/scheduled-tasks/hooks";
import {
  formatScheduledTimestamp as formatTimestamp,
  scheduledTaskAutoPauseReason,
  scheduledTaskError,
  scheduledTaskRefusal,
} from "@/core/scheduled-tasks/presentation";
import { RECIPES, type Recipe } from "@/core/scheduled-tasks/recipes";
import type {
  ScheduledTask,
  ScheduledTaskRun,
  SchedulerState,
} from "@/core/scheduled-tasks/types";
import { pathOfThread } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

const NONE = "—";

function ReuseThreadNotice({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <Alert className="border-warn bg-warn-bg">
      <TriangleAlertIcon className="text-warn" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{description}</AlertDescription>
    </Alert>
  );
}

/**
 * Why the times on this page are not going to happen.
 *
 * A task row says "enabled, next run <date>" and cannot say that no scheduler
 * is polling for it, which is how a workspace ends up displaying a next run
 * eight days in the past. This says the missing half, and says who fixes it.
 * Absent while the state is still loading: a banner that flashes "turned off"
 * on every page load would be its own lie.
 */
function SchedulerOffNotice({
  state,
  strings,
}: {
  state: SchedulerState;
  strings: {
    offTitle: string;
    offDescription: string;
    unavailableTitle: string;
    unavailableDescription: string;
    stoppedTitle: string;
    stoppedDescription: string;
  };
}) {
  // Title and body come from the same branch. A page that exists to end one
  // contradiction must not open with "Scheduling is turned off" over a body
  // that says it is turned on.
  const [title, description] =
    state.state === "unavailable"
      ? [strings.unavailableTitle, strings.unavailableDescription]
      : state.state === "not_running"
        ? [strings.stoppedTitle, strings.stoppedDescription]
        : [strings.offTitle, strings.offDescription];
  return (
    <Alert
      className="border-warn bg-warn-bg"
      data-testid="scheduler-off-notice"
    >
      <TriangleAlertIcon className="text-warn" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{description}</AlertDescription>
    </Alert>
  );
}

function TaskError({ error }: { error: string }) {
  const { t } = useI18n();
  const { sentence, detail } = scheduledTaskError(error, t);
  return (
    <>
      <p>{sentence}</p>
      {detail && (
        <details>
          <summary className="cursor-pointer underline">
            {t.scheduledTasks.outcome.details}
          </summary>
          <p className="break-words">{detail}</p>
        </details>
      )}
    </>
  );
}

/** A scheduled time already behind us. Shown beside the time itself, because
 * a date alone reads as upcoming and this page renders them absolutely.
 *
 * Only ever shown for an enabled task: pausing one leaves `next_run_at` where
 * it was, so a task somebody paused on Monday would otherwise be flagged
 * overdue on Thursday for doing exactly what they asked. */
function isPast(value: string | null): boolean {
  if (!value) {
    return false;
  }
  const date = new Date(value);
  return !Number.isNaN(date.getTime()) && date.getTime() < Date.now();
}

export default function ScheduledTasksPage() {
  const { t, locale } = useI18n();
  const listHeadingRef = useScheduledTaskListHeading();
  const st = t.scheduledTasks;
  const developerSurfacesVisible = useDeveloperSurfacesVisible();
  const searchParams = useSearchParams();
  const threadId = searchParams.get("thread_id");
  const addressedTaskId = searchParams.get("task_id");
  const addressedNoticeId = searchParams.get("notice_id");
  const allTasksQuery = useScheduledTasks();
  const { data: activeTaskLimit } = useFeatures(selectScheduledTaskLimit);
  const activeTaskCount = allTasksQuery.data?.filter(
    ({ status }) => status === "enabled" || status === "running",
  ).length;
  const quota =
    activeTaskLimit != null && activeTaskCount != null
      ? { count: activeTaskCount, limit: activeTaskLimit }
      : null;
  const quotaReached = quota !== null && quota.count >= quota.limit;
  const schedulerQuery = useSchedulerState();
  const threadTasksQuery = useThreadScheduledTasks(threadId);
  const data = threadId ? threadTasksQuery.data : allTasksQuery.data;
  const queryError = threadId ? threadTasksQuery.error : allTasksQuery.error;
  const loadRefusal =
    queryError && scheduledTaskRefusal(queryError, st.refusals, locale);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(
    addressedTaskId,
  );
  const [contextMode, setContextMode] = useState<
    "fresh_thread_per_run" | "reuse_thread"
  >(threadId ? "reuse_thread" : "fresh_thread_per_run");
  const [targetThreadId, setTargetThreadId] = useState(threadId ?? "");
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [createSchedule, setCreateSchedule] = useState<ScheduleValue>({
    schedule_type: "cron",
    schedule_spec: { cron: "0 9 * * *" },
    timezone: "",
  });
  const [statusFilter, setStatusFilter] = useState<
    "all" | "enabled" | "paused" | "running" | "completed" | "failed"
  >("all");
  const [typeFilter, setTypeFilter] = useState<"all" | "once" | "cron">("all");
  const [formError, setFormError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState("");
  const [editPrompt, setEditPrompt] = useState("");
  const [editSchedule, setEditSchedule] = useState<ScheduleValue>({
    schedule_type: "cron",
    schedule_spec: { cron: "0 9 * * *" },
    timezone: "UTC",
  });
  const [createNonce, setCreateNonce] = useState(0);
  const createFormRef = useRef<HTMLDivElement>(null);
  const createTitleRef = useRef<HTMLInputElement>(null);
  const taskDetailRef = useRef<HTMLDivElement>(null);
  const taskNameRef = useRef<HTMLHeadingElement>(null);
  const focusedNotice = useRef<string | null>(null);
  const openedAddress = useRef<string | null>(null);
  const filteredData = (data ?? []).filter((task) => {
    const statusPass = statusFilter === "all" || task.status === statusFilter;
    const typePass = typeFilter === "all" || task.schedule_type === typeFilter;
    return statusPass && typePass;
  });
  const selectedTask =
    filteredData.find((task) => task.id === selectedTaskId) ?? filteredData[0];
  const taskRunsQuery = useScheduledTaskRuns(selectedTask?.id);
  const noticesQuery = useScheduledTaskNotices();
  const { mutate: acknowledgeNotice } = useAcknowledgeScheduledTaskNotice();
  const createTask = useCreateScheduledTask();
  const updateTask = useUpdateScheduledTask(selectedTask?.id ?? "");
  const pauseTask = usePauseScheduledTask();
  const resumeTask = useResumeScheduledTask();
  const triggerTask = useTriggerScheduledTask();
  const deleteTask = useDeleteScheduledTask();

  const scheduleTypeLabel = (v: string) =>
    v === "cron"
      ? st.scheduleType.cron
      : v === "once"
        ? st.scheduleType.once
        : v;
  const statusLabel = (v: string) =>
    (st.status as Record<string, string>)[v] ?? v;
  const contextModeLabel = (v: string) =>
    v === "fresh_thread_per_run"
      ? st.context.fresh
      : v === "reuse_thread"
        ? st.context.reuse
        : v;
  const runTriggerLabel = (v: string) =>
    (st.runTrigger as Record<string, string>)[v] ?? v;
  const runStatusLabel = (v: string) =>
    (st.runStatus as Record<string, string>)[v] ?? v;
  const latestByTask = new Map(
    allTasksQuery.data?.map((task) => [task.id, task.latest_scheduled_run]),
  );
  const selectedTaskError = selectedTask
    ? (selectedTask.last_error ?? latestByTask.get(selectedTask.id)?.error)
    : null;
  const isFailing = (task: ScheduledTask) => {
    const latest = latestByTask.get(task.id);
    return (
      task.status === "enabled" &&
      task.schedule_type !== "once" &&
      (latest?.status === "failed" || latest?.status === "interrupted")
    );
  };
  const runSummary = (run: ScheduledTaskRun) =>
    `${runTriggerLabel(run.trigger)} · ${runStatusLabel(run.status)}`;
  const applyRecipe = (recipe: Recipe) => {
    const labels = st.recipes[recipe.titleKey];
    setTitle(labels.title);
    setPrompt(recipe.prompt);
    setCreateSchedule(recipe.schedule);
    setContextMode("fresh_thread_per_run");
    setCreateNonce((n) => n + 1);
  };
  const duplicateTask = (task: ScheduledTask) => {
    setTitle(`${task.title}${st.actions.duplicateTitleSuffix}`);
    setPrompt(task.prompt);
    setContextMode(task.context_mode);
    setTargetThreadId(task.thread_id ?? "");
    setCreateSchedule({
      schedule_type: task.schedule_type,
      schedule_spec: storedScheduleSpec(task),
      timezone: task.timezone,
    });
    setFormError(null);
    setCreateNonce((nonce) => nonce + 1);
    createFormRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
    createTitleRef.current?.focus();
  };

  useDocumentTitle(t.sidebar.scheduledTasks, t.pages.appName);

  useEffect(() => {
    openedAddress.current = null;
    focusedNotice.current = null;
    if (addressedTaskId) {
      setSelectedTaskId(addressedTaskId);
      setStatusFilter("all");
      setTypeFilter("all");
    }
  }, [addressedNoticeId, addressedTaskId]);

  useEffect(() => {
    if (
      addressedNoticeId &&
      addressedTaskId &&
      selectedTask?.id === addressedTaskId &&
      focusedNotice.current !== addressedNoticeId
    ) {
      focusedNotice.current = addressedNoticeId;
      taskNameRef.current?.focus();
    }
  }, [addressedNoticeId, addressedTaskId, selectedTask?.id]);

  useEffect(() => {
    if (
      !addressedTaskId ||
      selectedTask?.id !== addressedTaskId ||
      openedAddress.current === addressedTaskId
    ) {
      return;
    }
    if (!addressedNoticeId) {
      taskDetailRef.current?.scrollIntoView({ block: "nearest" });
    }
    if (!noticesQuery.isSuccess || noticesQuery.isFetching) return;
    openedAddress.current = addressedTaskId;
    const notice = noticesQuery.data?.find(
      (item) => item.task_id === addressedTaskId,
    );
    if (notice) acknowledgeNotice(notice);
  }, [
    acknowledgeNotice,
    addressedNoticeId,
    addressedTaskId,
    noticesQuery.data,
    noticesQuery.isFetching,
    noticesQuery.isSuccess,
    selectedTask?.id,
  ]);

  useEffect(() => {
    if (!selectedTaskId || !data) {
      return;
    }
    const stillVisible = filteredData.some(
      (task) => task.id === selectedTaskId,
    );
    if (!stillVisible) {
      setSelectedTaskId(filteredData[0]?.id ?? null);
      setEditing(false);
    }
  }, [data, filteredData, selectedTaskId]);

  useEffect(() => {
    if (!selectedTask) {
      setEditing(false);
      return;
    }
    setEditTitle(selectedTask.title);
    setEditPrompt(selectedTask.prompt);
    setEditSchedule({
      schedule_type: selectedTask.schedule_type,
      schedule_spec: storedScheduleSpec(selectedTask),
      timezone: selectedTask.timezone || "UTC",
    });
    // Depend on id only so a background refetch (same task, new object reference)
    // does not wipe edits in progress.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTask?.id]);

  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader />
      <WorkspaceBody className="overflow-y-auto overscroll-contain">
        <div className="mx-auto flex w-full max-w-(--container-width-md) flex-col gap-4 p-6">
          <h1
            ref={listHeadingRef}
            className="self-start text-2xl font-semibold"
            data-scheduled-tasks-heading
            tabIndex={-1}
          >
            {t.sidebar.scheduledTasks}
          </h1>
          {quota && (
            <p className="text-muted-foreground text-sm">
              {st.quota.count(quota.count, quota.limit)}
            </p>
          )}
          {schedulerQuery.data && !schedulerQuery.data.running ? (
            <SchedulerOffNotice
              state={schedulerQuery.data}
              strings={st.scheduler}
            />
          ) : null}
          <div
            ref={createFormRef}
            className="grid gap-2 rounded-lg border p-4"
            data-testid="scheduled-task-create-form"
          >
            <div className="font-medium">{st.create.title}</div>
            {/* The recipes are about repositories, issue triage and trending
                releases; under `ui.profile: business` they are kept for
                administrators, and everyone else writes their own prompt. */}
            {developerSurfacesVisible && (
              <div
                className="flex flex-wrap items-center gap-1"
                data-testid="schedule-recipes"
              >
                <span className="text-muted-foreground text-sm">
                  {st.recipes.label}:
                </span>
                {RECIPES.map((recipe) => (
                  <Button
                    key={recipe.id}
                    variant="outline"
                    size="sm"
                    onClick={() => applyRecipe(recipe)}
                  >
                    <span aria-hidden>{recipe.icon}</span>
                    {st.recipes[recipe.titleKey].title}
                  </Button>
                ))}
              </div>
            )}
            <div className="flex gap-2">
              <Button
                variant={
                  contextMode === "fresh_thread_per_run" ? "default" : "outline"
                }
                size="sm"
                onClick={() => setContextMode("fresh_thread_per_run")}
              >
                {st.context.fresh}
              </Button>
              <Button
                variant={contextMode === "reuse_thread" ? "default" : "outline"}
                size="sm"
                onClick={() => setContextMode("reuse_thread")}
              >
                {st.context.reuse}
              </Button>
            </div>
            {contextMode === "reuse_thread" && (
              <>
                <Input
                  value={targetThreadId}
                  onChange={(event) => setTargetThreadId(event.target.value)}
                  placeholder={st.context.threadIdPlaceholder}
                />
                <ReuseThreadNotice
                  title={st.context.reuseNoticeTitle}
                  description={st.context.reuseNoticeDescription}
                />
              </>
            )}
            <Input
              ref={createTitleRef}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder={st.create.taskTitle}
            />
            <Textarea
              rows={4}
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder={st.create.prompt}
            />
            <ScheduledTaskScheduleInput
              key={createNonce}
              initial={createSchedule}
              onChange={setCreateSchedule}
            />
            {formError && (
              <div className="text-destructive text-sm">{formError}</div>
            )}
            {quota && quotaReached && (
              <p
                id="schedule-create-limit"
                className="text-muted-foreground text-sm"
              >
                {quota.count > quota.limit
                  ? st.quota.aboveLimit(quota.count, quota.limit)
                  : st.quota.atLimit}
              </p>
            )}
            <Button
              onClick={() => {
                const hasSchedule =
                  Boolean(createSchedule.schedule_spec.cron) ||
                  Boolean(createSchedule.schedule_spec.run_at);
                if (
                  !title ||
                  !prompt ||
                  !hasSchedule ||
                  (contextMode === "reuse_thread" && !targetThreadId)
                ) {
                  setFormError(st.create.fillRequired);
                  return;
                }
                setFormError(null);
                createTask.mutate(
                  {
                    context_mode: contextMode,
                    thread_id:
                      contextMode === "reuse_thread" ? targetThreadId : null,
                    title,
                    prompt,
                    schedule_type: createSchedule.schedule_type,
                    schedule_spec: createSchedule.schedule_spec,
                    timezone: createSchedule.timezone || "UTC",
                  },
                  {
                    onSuccess: () => {
                      // Clear the form so a follow-up task starts fresh.
                      setTitle("");
                      setPrompt("");
                      setTargetThreadId("");
                      setContextMode("fresh_thread_per_run");
                      setCreateSchedule({
                        schedule_type: "cron",
                        schedule_spec: { cron: "0 9 * * *" },
                        timezone: "",
                      });
                      setCreateNonce((n) => n + 1);
                    },
                  },
                );
              }}
              disabled={
                quotaReached ||
                !title ||
                !prompt ||
                (!createSchedule.schedule_spec.cron &&
                  !createSchedule.schedule_spec.run_at) ||
                (contextMode === "reuse_thread" && !targetThreadId) ||
                createTask.isPending
              }
              aria-describedby={
                quotaReached ? "schedule-create-limit" : undefined
              }
            >
              {st.create.submit}
            </Button>
          </div>
          {threadId && (
            <div className="text-muted-foreground text-sm">
              {st.detail.filteredByThread.replace("{id}", threadId)}
            </div>
          )}
          {queryError ? (
            <div
              className="text-destructive text-sm"
              data-testid="scheduled-task-load-error"
            >
              {loadRefusal ? (
                <>
                  <p>{loadRefusal.sentence}</p>
                  {loadRefusal.detail && (
                    <p className="wrap-anywhere">{loadRefusal.detail}</p>
                  )}
                </>
              ) : (
                `${st.detail.loadFailed}: ${queryError.message}`
              )}
            </div>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button
              variant={statusFilter === "all" ? "default" : "outline"}
              size="sm"
              onClick={() => setStatusFilter("all")}
            >
              {st.filters.allStatuses}
            </Button>
            <Button
              variant={statusFilter === "enabled" ? "default" : "outline"}
              size="sm"
              onClick={() => setStatusFilter("enabled")}
            >
              {st.filters.enabled}
            </Button>
            <Button
              variant={statusFilter === "paused" ? "default" : "outline"}
              size="sm"
              onClick={() => setStatusFilter("paused")}
            >
              {st.filters.paused}
            </Button>
            <Button
              variant={statusFilter === "completed" ? "default" : "outline"}
              size="sm"
              onClick={() => setStatusFilter("completed")}
            >
              {st.filters.completed}
            </Button>
            <Button
              variant={statusFilter === "failed" ? "default" : "outline"}
              size="sm"
              onClick={() => setStatusFilter("failed")}
            >
              {st.filters.failed}
            </Button>
            <Button
              variant={typeFilter === "all" ? "default" : "outline"}
              size="sm"
              onClick={() => setTypeFilter("all")}
            >
              {st.filters.allTypes}
            </Button>
            <Button
              variant={typeFilter === "cron" ? "default" : "outline"}
              size="sm"
              onClick={() => setTypeFilter("cron")}
            >
              {st.filters.cron}
            </Button>
            <Button
              variant={typeFilter === "once" ? "default" : "outline"}
              size="sm"
              onClick={() => setTypeFilter("once")}
            >
              {st.filters.once}
            </Button>
          </div>
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
            <div
              data-testid="scheduled-task-list"
              className="flex flex-col gap-3"
            >
              {filteredData.map((task) => {
                const isSelected = selectedTask?.id === task.id;
                const pauseReason =
                  task.status === "paused"
                    ? scheduledTaskAutoPauseReason(task.last_error, t)
                    : null;
                return (
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    key={task.id}
                    onClick={() => {
                      setSelectedTaskId(task.id);
                      const notice = noticesQuery.data?.find(
                        (item) => item.task_id === task.id,
                      );
                      if (notice) acknowledgeNotice(notice);
                    }}
                    data-testid={`scheduled-task-item-${task.id}`}
                    className={cn(
                      "rounded-lg border p-4 text-left",
                      isSelected ? "border-foreground" : "border-border",
                    )}
                  >
                    <div className="font-medium">{task.title}</div>
                    <div className="text-muted-foreground text-sm">
                      {scheduleTypeLabel(task.schedule_type)} ·{" "}
                      {isFailing(task) ? (
                        <span className="text-warn font-medium">
                          {st.outcome.failing}
                        </span>
                      ) : (
                        statusLabel(task.status)
                      )}
                    </div>
                    {pauseReason && (
                      <p className="text-muted-foreground mt-1 text-sm">
                        {pauseReason}
                      </p>
                    )}
                  </button>
                );
              })}
            </div>
            <div
              ref={taskDetailRef}
              className="rounded-lg border p-4"
              data-testid="scheduled-task-detail"
            >
              {selectedTask ? (
                <div className="flex flex-col gap-3">
                  <div className="flex items-start justify-between gap-3">
                    <h2
                      ref={taskNameRef}
                      tabIndex={-1}
                      className="text-lg font-semibold"
                    >
                      {selectedTask.title}
                    </h2>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setEditing((value) => !value)}
                    >
                      {editing ? st.actions.cancelEdit : st.actions.edit}
                    </Button>
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {st.detail.contextMode}:{" "}
                    {contextModeLabel(selectedTask.context_mode)}
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {selectedTask.context_mode === "reuse_thread"
                      ? `${st.detail.thread}: ${selectedTask.thread_id ?? NONE}`
                      : `${st.detail.lastThread}: ${selectedTask.last_thread_id ?? NONE}`}
                  </div>
                  {selectedTask.context_mode === "reuse_thread" && (
                    <ReuseThreadNotice
                      title={st.context.reuseNoticeTitle}
                      description={st.context.reuseNoticeDescription}
                    />
                  )}
                  <div className="text-muted-foreground text-sm">
                    {st.detail.schedule}:{" "}
                    {scheduleTypeLabel(selectedTask.schedule_type)}
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {st.detail.nextRun}:{" "}
                    {formatTimestamp(selectedTask.next_run_at, locale)}
                    {selectedTask.status === "enabled" &&
                    isPast(selectedTask.next_run_at) ? (
                      <span
                        className="text-warn ml-2"
                        data-testid="scheduled-task-next-run-overdue"
                      >
                        ({st.scheduler.overdue})
                      </span>
                    ) : null}
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {st.detail.lastRun}:{" "}
                    {formatTimestamp(selectedTask.last_run_at, locale)}
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {st.detail.lastRunId}: {selectedTask.last_run_id ?? NONE}
                  </div>
                  <div className="text-muted-foreground text-sm">
                    {st.detail.lastError}
                    {selectedTaskError ? (
                      <TaskError error={selectedTaskError} />
                    ) : (
                      <p>{NONE}</p>
                    )}
                  </div>
                  {editing ? (
                    <div className="flex flex-col gap-2 rounded-lg border p-3">
                      <Input
                        value={editTitle}
                        onChange={(event) => setEditTitle(event.target.value)}
                        placeholder={st.edit.titlePlaceholder}
                      />
                      <Textarea
                        rows={4}
                        value={editPrompt}
                        onChange={(event) => setEditPrompt(event.target.value)}
                        placeholder={st.edit.promptPlaceholder}
                      />
                      <ScheduledTaskScheduleInput
                        key={selectedTask.id}
                        initial={editSchedule}
                        onChange={setEditSchedule}
                        scheduleTypeLocked
                      />
                      <Button
                        size="sm"
                        onClick={() =>
                          updateTask.mutate({
                            title: editTitle,
                            prompt: editPrompt,
                            schedule_spec: editSchedule.schedule_spec,
                            timezone: editSchedule.timezone || "UTC",
                          })
                        }
                        disabled={
                          updateTask.isPending ||
                          !(editSchedule.schedule_type === "once"
                            ? editSchedule.schedule_spec.run_at
                            : editSchedule.schedule_spec.cron)
                        }
                      >
                        {st.edit.submit}
                      </Button>
                    </div>
                  ) : (
                    <div className="text-sm">{selectedTask.prompt}</div>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={
                        quotaReached && selectedTask.status === "paused"
                      }
                      aria-describedby={
                        quotaReached && selectedTask.status === "paused"
                          ? "schedule-resume-limit"
                          : undefined
                      }
                      onClick={() =>
                        selectedTask.status === "paused"
                          ? resumeTask.mutate(selectedTask.id)
                          : pauseTask.mutate(selectedTask.id)
                      }
                    >
                      {selectedTask.status === "paused"
                        ? st.actions.resume
                        : st.actions.pause}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => triggerTask.mutate(selectedTask.id)}
                    >
                      {st.actions.trigger}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => duplicateTask(selectedTask)}
                    >
                      <CopyIcon />
                      {st.actions.duplicate}
                    </Button>
                    <Button
                      variant="destructive"
                      size="sm"
                      onClick={() => setDeleteOpen(true)}
                    >
                      {st.actions.delete}
                    </Button>
                  </div>
                  {quotaReached && selectedTask.status === "paused" && (
                    <p
                      id="schedule-resume-limit"
                      className="text-muted-foreground text-sm"
                    >
                      {st.quota.atLimit}
                    </p>
                  )}
                  <div data-testid="scheduled-task-runs">
                    {(taskRunsQuery.data ?? []).length === 1
                      ? st.detail.runsCountOne.replace(
                          "{count}",
                          String((taskRunsQuery.data ?? []).length),
                        )
                      : st.detail.runsCount.replace(
                          "{count}",
                          String((taskRunsQuery.data ?? []).length),
                        )}
                  </div>
                  <div
                    className="flex flex-col gap-2"
                    data-testid="scheduled-task-run-list"
                  >
                    {(taskRunsQuery.data ?? []).length > 0 ? (
                      (taskRunsQuery.data ?? []).map((run) => (
                        <div
                          key={run.id}
                          className="rounded-md border p-3 text-sm"
                        >
                          <div className="font-medium">{runSummary(run)}</div>
                          {run.run_id ? (
                            <>
                              <Link
                                className="control-target text-primary inline-flex items-center underline"
                                href={pathOfThread(run.thread_id)}
                              >
                                {st.outcome.openConversation}
                              </Link>
                              <p className="text-muted-foreground text-xs">
                                {run.run_id}
                              </p>
                            </>
                          ) : (
                            <p className="text-muted-foreground text-xs">
                              {st.outcome.noConversation}
                            </p>
                          )}
                          <div className="text-muted-foreground text-xs">
                            {formatTimestamp(run.scheduled_for, locale)}
                          </div>
                          {run.error && (
                            <div className="text-destructive text-xs">
                              <TaskError error={run.error} />
                            </div>
                          )}
                        </div>
                      ))
                    ) : (
                      <div className="text-muted-foreground text-sm">
                        {st.detail.noRuns}
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div className="text-muted-foreground text-sm">
                  {st.detail.noSelection}
                </div>
              )}
            </div>
          </div>
        </div>
      </WorkspaceBody>

      {/* Delete confirm — follows the agent-card confirm pattern. */}
      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{st.actions.delete}</DialogTitle>
            <DialogDescription>{st.deleteConfirm}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setDeleteOpen(false)}
              disabled={deleteTask.isPending}
            >
              {t.common.cancel}
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                if (selectedTask) {
                  deleteTask.mutate(selectedTask.id, {
                    onSuccess: () => setDeleteOpen(false),
                  });
                }
              }}
              disabled={deleteTask.isPending}
            >
              {deleteTask.isPending ? t.common.loading : st.actions.delete}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </WorkspaceContainer>
  );
}
