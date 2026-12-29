"use client";
import { TriangleAlertIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  useDialogOpen,
  closeWorkspaceDialogThen,
} from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { GatewayApiError } from "@/core/api/errors";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import {
  useCreateScheduledTask,
  useUpdateScheduledTask,
} from "@/core/scheduled-tasks/hooks";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

import { TaskPicker } from "./scheduled-task-picker";
import { Refusal } from "./scheduled-task-refusal";
import {
  ScheduledTaskScheduleInput,
  type ScheduleValue,
} from "./scheduled-task-schedule-input";
import { useWorkspaceNavigationGuard } from "./workspace-navigation";

export function ScheduledTaskForm({
  editing,
  source,
  conversation,
  conversationTitle,
  administrator,
  provider,
  cancel,
  backRef,
  onSaved,
  showAll,
  showCurrent,
  suspended,
}: {
  editing: ScheduledTask | null;
  source: ScheduledTask | null;
  conversation: string | null;
  conversationTitle: string | null;
  administrator: boolean;
  provider?: string;
  cancel: () => void;
  backRef: React.RefObject<((action?: () => void) => void) | null>;
  onSaved: (task: ScheduledTask) => void;
  showAll: () => void;
  showCurrent: () => void;
  suspended: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = t.scheduledTasks.editor;
  const task = editing ?? source;
  const again =
    editing?.schedule_type === "once" &&
    ["completed", "cancelled", "failed"].includes(editing.status);
  const created = useCreateScheduledTask();
  const updated = useUpdateScheduledTask(editing?.id ?? "");
  const [title, setTitle] = useState(
    editing?.title ??
      (source
        ? scheduledTaskOverviewTranslations(locale).copyTitle(source.title)
        : ""),
  );
  const [prompt, setPrompt] = useState(task?.prompt ?? "");
  const [initial] = useState<ScheduleValue>(() =>
    task
      ? {
          schedule_type: task.schedule_type,
          schedule_spec: again ? {} : task.schedule_spec,
          timezone: task.timezone,
        }
      : {
          schedule_type: "cron",
          schedule_spec: { cron: "0 8 * * *" },
          timezone: "",
        },
  );
  const [schedule, setSchedule] = useState(initial);
  const [same, setSame] = useState(
    task ? task.context_mode === "reuse_thread" : !!conversation,
  );
  const [target, setTarget] = useState(task?.thread_id ?? conversation ?? "");
  const [chosen, setChosen] = useState<string>();
  const [picker, setPicker] = useState(false);
  const conversationButton = useRef<HTMLButtonElement>(null);
  const [dirty, setDirty] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState<Error>();
  const [leave, setLeave] = useState<{
    destination?: string;
    action?: () => void;
  }>();
  const heading = useRef<HTMLHeadingElement>(null);
  const notice = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLFormElement>(null);
  const keep = useRef<HTMLButtonElement>(null);
  const guard = useWorkspaceNavigationGuard();
  const router = useRouter();
  const [previewing, setPreviewing] = useState(false);
  const busy = created.isPending || updated.isPending;
  const invalidName = attempt > 0 && !title.trim();
  const invalidPrompt = attempt > 0 && !prompt.trim();
  const invalidTarget = attempt > 0 && same && !target;
  const offline = error && !(error instanceof GatewayApiError);
  const headingText = again ? copy.again : editing ? copy.edit : copy.newTask;
  const code = error instanceof GatewayApiError ? error.code : null;
  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);
  useLayoutEffect(() => {
    if (error) notice.current?.focus();
  }, [error]);
  useDialogOpen({
    open: dirty && !leave && !suspended,
    onOpenChange: (open) => {
      if (!open) setLeave({});
    },
  });
  useLayoutEffect(() => {
    if (suspended) return;
    backRef.current = (action = cancel) =>
      dirty ? setLeave({ action }) : action();
    if (guard)
      guard.current = (destination) => {
        if (!dirty) return false;
        setLeave({ destination });
        return true;
      };
    return () => {
      backRef.current = null;
      if (guard) guard.current = null;
    };
  }, [dirty, guard, cancel, backRef, suspended]);
  function exit(action: () => void) {
    if (dirty && !leave)
      closeWorkspaceDialogThen(() => setDirty(false), action);
    else action();
  }
  const lastAttempt = useRef(0);
  useLayoutEffect(() => {
    if (!attempt || attempt === lastAttempt.current) return;
    const invalid = root.current?.querySelector<HTMLElement>(
      '[aria-invalid="true"],[data-invalid="true"]',
    );
    // Keep the submit action available while the expression is being checked.
    if (!invalid && previewing && !leave) return;
    lastAttempt.current = attempt;
    if (leave) return;
    if (invalid) {
      invalid.focus();
      return;
    }
    const payload = {
      title: title.trim(),
      prompt: prompt.trim(),
      context_mode: same
        ? ("reuse_thread" as const)
        : ("fresh_thread_per_run" as const),
      thread_id: same ? target : null,
      ...schedule,
      // The server keeps the age of words that are sent as the source has them.
      ...(source
        ? {
            words_from: {
              task_id: source.id,
              unaltered:
                prompt.trim() === source.prompt.trim()
                  ? ["words" as const]
                  : [],
            },
          }
        : {}),
    };
    const handlers = {
      onSuccess: (saved: ScheduledTask) => exit(() => onSaved(saved)),
      onError: (e: Error) => setError(e),
    };
    if (editing) updated.mutate(payload, handlers);
    else created.mutate(payload, handlers);
  });
  return (
    <form
      ref={root}
      noValidate
      className="flex h-full min-w-0 flex-col"
      data-testid={
        editing ? "scheduled-task-edit-form" : "scheduled-task-create-form"
      }
      onChange={(event) => {
        if (!event.currentTarget.contains(event.target)) return;
        lastAttempt.current = attempt;
        setDirty(true);
      }}
      onSubmit={(event) => {
        event.preventDefault();
        if (!busy) {
          setError(undefined);
          setAttempt((n) => n + 1);
        }
      }}
    >
      <div className="grid min-h-0 min-w-0 flex-1 auto-rows-max gap-4 overflow-y-auto px-4 py-5 wrap-anywhere">
        <h1 ref={heading} tabIndex={-1} className="text-lg font-semibold">
          {headingText}
        </h1>
        {error && (
          <div>
            <Refusal
              form
              noticeRef={notice}
              error={error}
              administrator={administrator}
              provider={provider}
              retry={() => root.current?.requestSubmit()}
            />
            {code === "task_changed" && (
              <Button type="button" variant="outline" onClick={showCurrent}>
                {copy.current}
              </Button>
            )}
            {code === "task_not_found" && (
              <Button
                type="button"
                variant="outline"
                onClick={() => exit(showAll)}
              >
                {scheduledTaskOverviewTranslations(locale).showAll}
              </Button>
            )}
          </div>
        )}
        <div>
          <label className="text-sm font-semibold" htmlFor="task-name">
            {copy.name}
          </label>
          <Input
            id="task-name"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            aria-invalid={invalidName}
            aria-describedby={invalidName ? "name-error" : undefined}
          />
          {invalidName && (
            <p id="name-error" className="text-bad mt-1.5 text-sm">
              <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
              {copy.needName}
            </p>
          )}
        </div>
        <div>
          <label className="text-sm font-semibold" htmlFor="task-instruction">
            {copy.prompt(t.pages.appName)}
          </label>
          <Textarea
            id="task-instruction"
            className="min-h-36 text-base"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            aria-invalid={invalidPrompt}
            aria-describedby={
              invalidPrompt ? "prompt-error prompt-help" : "prompt-help"
            }
          />
          {invalidPrompt && (
            <p id="prompt-error" className="text-bad mt-1.5 text-sm">
              <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
              {copy.needPrompt}
            </p>
          )}
          <p id="prompt-help" className="text-muted-foreground mt-1.5 text-sm">
            {copy.help}
          </p>
        </div>
        <ScheduledTaskScheduleInput
          initial={initial}
          onChange={setSchedule}
          onPreviewPending={setPreviewing}
          submitted={attempt > 0}
          onDirty={() => setDirty(true)}
        />
        <fieldset className="grid min-w-0 gap-2">
          <legend className="mb-2 font-semibold">{copy.where}</legend>
          {[false, true].map((reuse) => (
            <label
              data-theme-part="card"
              key={String(reuse)}
              className="control-target has-checked:border-primary has-checked:bg-accent flex items-start gap-2 rounded-xl border p-3"
            >
              <input
                type="radio"
                name="destination"
                aria-label={reuse ? copy.reuse : copy.fresh}
                checked={same === reuse}
                onChange={() => setSame(reuse)}
              />
              <span>
                {reuse ? copy.reuse : copy.fresh}
                <span className="text-muted-foreground block text-sm">
                  {reuse ? copy.reuseHelp : copy.freshHelp}
                </span>
              </span>
            </label>
          ))}
          {same && (
            <>
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
                <span>
                  {target
                    ? (chosen ??
                      conversationTitle ??
                      t.agentInstances.conversations.untitled)
                    : copy.none}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  ref={conversationButton}
                  aria-invalid={invalidTarget}
                  aria-describedby={
                    invalidTarget ? "conversation-error" : undefined
                  }
                  onClick={() => setPicker(true)}
                >
                  {target ? copy.change : copy.choose}
                </Button>
              </div>
              {invalidTarget && (
                <p id="conversation-error" className="text-bad mt-1.5 text-sm">
                  <TriangleAlertIcon
                    aria-hidden
                    className="mr-1 inline size-4"
                  />
                  {copy.needChat}
                </p>
              )}
              <p className="text-muted-foreground text-sm">{copy.wait}</p>
              {picker && (
                <TaskPicker
                  kind="chat"
                  returnFocus={conversationButton}
                  selected={target}
                  choose={(id, name) => {
                    setTarget(id);
                    setChosen(name);
                    setDirty(true);
                  }}
                  close={() => setPicker(false)}
                />
              )}
            </>
          )}
        </fieldset>
        {editing &&
          (!!editing.goal_objective ||
            !!editing.stop_condition ||
            !!editing.end_at ||
            editing.max_runs != null) && <p>{copy.bounds}</p>}
        <p className="text-muted-foreground text-sm">{copy.access}</p>
      </div>
      <div className="bg-background grid shrink-0 grid-cols-2 gap-2 border-t p-3">
        <Button
          type="button"
          variant="outline"
          onClick={() => backRef.current?.()}
        >
          {copy.cancel}
        </Button>
        <Button type="submit" aria-busy={busy || previewing}>
          {busy
            ? copy.saving
            : offline
              ? copy.retry
              : editing && !again
                ? copy.save
                : copy.schedule}
        </Button>
      </div>
      {leave && (
        <Dialog
          open
          historyEntry={false}
          onOpenChange={(open) => {
            if (!open) setLeave(undefined);
          }}
        >
          <DialogContent
            onOpenAutoFocus={(e) => {
              e.preventDefault();
              keep.current?.focus();
            }}
          >
            <DialogHeader>
              <DialogTitle>
                {editing ? copy.leaveEdit : copy.leaveNew}
              </DialogTitle>
              <DialogDescription>
                {editing ? copy.discardEdit : copy.discardNew}
              </DialogDescription>
            </DialogHeader>
            <div className="grid grid-cols-2 gap-2">
              <Button
                ref={keep}
                type="button"
                variant="outline"
                onClick={() => setLeave(undefined)}
              >
                {copy.keep}
              </Button>
              <Button
                type="button"
                variant="outline"
                className="text-bad"
                onClick={() =>
                  leave.destination
                    ? router.push(leave.destination)
                    : (leave.action ?? cancel)()
                }
              >
                {copy.leave}
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </form>
  );
}
