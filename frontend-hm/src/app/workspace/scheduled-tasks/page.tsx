"use client";

import {
  ChevronLeftIcon,
  CopyIcon,
  EllipsisIcon,
  PauseIcon,
  PencilIcon,
  PlayIcon,
  PlusIcon,
  Trash2Icon,
  TriangleAlertIcon,
} from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { SidebarTrigger } from "@/components/ui/sidebar";
import {
  newestAnswer,
  ScheduledTaskDetails,
  TaskOverviewActions,
} from "@/components/workspace/scheduled-task-details";
import { ScheduledTaskForm } from "@/components/workspace/scheduled-task-form";
import {
  ScheduledTaskList,
  taskTimeFormat,
} from "@/components/workspace/scheduled-task-list";
import { useScheduledTaskListHeading } from "@/components/workspace/scheduled-task-notices";
import { Refusal } from "@/components/workspace/scheduled-task-refusal";
import { EditSynthTask } from "@/components/workspace/tasks/edit-synth-task";
import { MenuAction } from "@/components/workspace/tasks/menu-action";
import { SynthTaskPage } from "@/components/workspace/tasks/synth-task-page";
import { TaskForm } from "@/components/workspace/tasks/task-form";
import { TASK_FOOT } from "@/components/workspace/tasks/task-menu";
import { useKept } from "@/components/workspace/tasks/use-kept";
import { WorkspaceContainer } from "@/components/workspace/workspace-container";
import { synthURL } from "@/core/agent-instances/addresses";
import type { SynthView } from "@/core/agent-instances/synths";
import { GatewayApiError } from "@/core/api/errors";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding, useDocumentTitle, useFeatures } from "@/core/features";
import {
  selectAgentInstances,
  selectScheduledTaskLimit,
  selectSynthTasks,
} from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import {
  useAcknowledgeScheduledTaskNotice,
  useDeleteScheduledTask,
  usePauseScheduledTask,
  useResumeScheduledTask,
  useScheduledTaskNotices,
  useTaskDestination,
  useScheduledTaskRuns,
  useScheduledTasks,
  useSchedulerState,
  useThreadScheduledTasks,
  useTriggerScheduledTask,
} from "@/core/scheduled-tasks/hooks";
import { taskOverview, taskState } from "@/core/scheduled-tasks/task-overview";
import type {
  ScheduledTask,
  SchedulerState,
} from "@/core/scheduled-tasks/types";
import { isSynthTask, type AnyTask, type Given } from "@/core/synth-tasks/api";
import { copyOf } from "@/core/synth-tasks/form";
import { addressOf } from "@/core/synth-tasks/given";
import { useComingTime } from "@/core/tasks/coming-time";
import { taskURL } from "@/core/tasks/state";
import { leaveFor } from "@/core/tasks/way-back";
import { useThreadMetadata } from "@/core/threads/hooks";
import { titleOfThread } from "@/core/threads/utils";
import { cn } from "@/lib/utils";

const address = "/workspace/scheduled-tasks";

type Selection = {
  task?: string | null;
  conversation?: string | null;
  form?: "new" | "edit";
  notice?: string;
  /** The synth on whose page the task was chosen. */
  from?: string;
  /** One of its earlier times. */
  time?: string;
};
type TaskFormStart = NonNullable<ComponentProps<typeof TaskForm>["start"]>;
type Action = "run" | "pause" | "resume" | "delete";
type PageResult = {
  taskId: string;
  message?: "scheduled" | "saved";
  optimistic?: ScheduledTask;
  runThread?: string | null;
  manualAt?: string;
};

function scheduleAddress({
  task,
  conversation,
  form,
  notice,
  from,
  time,
}: Selection) {
  const params = new URLSearchParams();
  if (task) params.set("task", task);
  if (from) params.set("from", from);
  if (time) params.set("time", time);
  if (conversation) params.set("conversation", conversation);
  if (form) params.set(form, "1");
  if (notice) params.set("notice_id", notice);
  const query = params.toString();
  return address + (query ? "?" + query : "");
}

function SchedulerNotice({
  state,
  details,
  children,
}: {
  state: SchedulerState;
  details?: boolean;
  children?: ReactNode;
}) {
  const { t, locale } = useI18n();
  const { profile: provider } = useBranding();
  const { schedulerCopy: copy, askAdmin } =
    scheduledTaskOverviewTranslations(locale);
  if (state.state === "running") return null;
  const description = details
    ? {
        not_running: copy.taskNotRunning,
        disabled_by_configuration: copy.taskDisabled,
        unavailable: copy.taskUnavailable,
      }[state.state]
    : copy[state.state];
  const providerAction = provider
    ? {
        not_running: copy.askStart,
        disabled_by_configuration: copy.askSwitchOn,
        unavailable: copy.askAdd,
      }[state.state](provider.name)
    : askAdmin;
  return (
    <div
      className="bg-warn-bg border-warn/45 flex gap-3 rounded-lg border p-3 wrap-anywhere"
      data-testid="scheduler-off-notice"
    >
      <TriangleAlertIcon
        className="text-warn mt-0.5 size-5 shrink-0"
        aria-hidden
      />
      <div className="min-w-0 space-y-2 text-sm">
        <p>{description}</p>
        <p>{providerAction}</p>
        {provider?.support_url && (
          <a
            className="control-target text-primary inline-flex items-center underline"
            href={provider.support_url}
            target="_blank"
            rel="noopener noreferrer"
            referrerPolicy="no-referrer"
          >
            {t.blocking.supportLine(provider.name)}
          </a>
        )}
        {children}
      </div>
    </div>
  );
}

export default function ScheduledTasksPage() {
  const { t, locale } = useI18n();
  const router = useRouter();
  const synthTasks = useFeatures(selectSynthTasks).data === true;
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const { providerName } = useBranding();
  const provider = administrator ? (providerName ?? undefined) : undefined;
  const copy = scheduledTaskOverviewTranslations(locale);
  const texts = taskListsTranslations(locale);
  const params = useSearchParams();
  const taskId = params.get("task") ?? params.get("task_id");
  const conversation = params.get("conversation") ?? params.get("thread_id");
  const notice = params.get("notice_id");
  const newForm = params.get("new") === "1";
  const editForm = params.get("edit") === "1";
  const from = synthTasks ? (params.get("from") ?? undefined) : undefined;
  const assignment = params.get("assignment");
  const view =
    synthTasks &&
    !newForm &&
    !editForm &&
    (assignment === "history" || assignment === "close")
      ? assignment
      : null;
  const time = synthTasks && !newForm && !editForm ? params.get("time") : null;
  const registerListHeading = useScheduledTaskListHeading();
  const listHeading = useRef<HTMLHeadingElement | null>(null);
  const listHeadingRef = useCallback(
    (node: HTMLHeadingElement | null) => {
      listHeading.current = node;
      registerListHeading?.(node);
    },
    [registerListHeading],
  );
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const previousTaskId = useRef(taskId);
  const more = useRef<HTMLButtonElement>(null);
  const afterClose = useRef<(() => void) | null>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const focusOpen = useRef<HTMLAnchorElement>(null);
  const focusResume = useRef<HTMLButtonElement>(null);
  const focusStatus = useRef<HTMLDivElement>(null);
  const refusalRef = useRef<HTMLDivElement>(null);
  const listPosition = useRef(0);
  const listScroll = useRef<HTMLDivElement>(null);
  const nextFocus = useRef<
    "heading" | "opener" | "open" | "resume" | "status" | "list" | null
  >(null);
  const acknowledged = useRef<string | null>(null);
  const [menu, setMenu] = useState<"more" | "delete" | null>(null);
  const [formSource, setFormSource] = useState<ScheduledTask | null>(null);
  // What the form for a new task starts with, coming from a synth's one.
  const [formStart, setFormStart] = useState<{
    start: TaskFormStart;
    synth: SynthView;
  } | null>(null);
  const [outcome, setOutcome] = useState<PageResult | null>(null);
  const [refusal, setRefusal] = useState<{
    taskId: string;
    action: Action;
    error: Error;
  } | null>(null);

  const allTasks = useScheduledTasks(synthTasks);
  const scheduler = useSchedulerState();
  const threadTasks = useThreadScheduledTasks(conversation, { poll: true });
  const query = conversation ? threadTasks : allTasks;
  const own = conversation
    ? threadTasks.data
    : allTasks.data?.filter(
        (item): item is ScheduledTask => !isSynthTask(item),
      );
  const ofSynths =
    synthTasks && !conversation
      ? allTasks.data?.filter(isSynthTask)
      : undefined;
  const { data: agentInstances } = useFeatures(selectAgentInstances);
  const listed = (own?.length ?? 0) + (ofSynths?.length ?? 0) > 0;
  const hasSynth = synthTasks && !!agentInstances?.synths.mine;
  const notices = useScheduledTaskNotices();
  const acknowledge = useAcknowledgeScheduledTaskNotice();
  const { data: limit } = useFeatures(selectScheduledTaskLimit);
  const active = allTasks.data?.filter(
    ({ status }) => status === "enabled" || status === "running",
  ).length;
  const quota =
    active != null && limit != null ? { count: active, limit } : null;
  const atLimit = quota && quota.count >= quota.limit;
  const limits = synthTasks
    ? { over: texts.overLimit, reached: texts.limit }
    : { over: copy.overLimit, reached: copy.newLimit };
  const quotaText = atLimit
    ? quota.count > quota.limit
      ? limits.over(quota.count, quota.limit)
      : limits.reached(quota.limit)
    : null;
  const serverTask = own?.find((task) => task.id === taskId);
  const currentOutcome = outcome?.taskId === taskId ? outcome : null;
  const selected = serverTask ?? currentOutcome?.optimistic;
  const task =
    currentOutcome?.optimistic &&
    selected &&
    currentOutcome.optimistic.updated_at >= selected.updated_at &&
    currentOutcome.optimistic.last_run_id === selected.last_run_id
      ? { ...selected, ...currentOutcome.optimistic }
      : selected;
  const runs = useScheduledTaskRuns(task?.id);
  const history = runs.isRefetchError ? [] : (runs.data ?? []);
  const overview = task && taskOverview(task, history);
  const [reviewing, setReviewing] = useState<string>();
  const suspended = !!reviewing && reviewing === taskId && !editForm;
  const edited = useKept(
    synthTasks && !newForm && (editForm || suspended) ? taskId : null,
    task,
  );
  const target = newForm ? formSource : (task ?? edited);
  const destinationId =
    target?.context_mode === "reuse_thread" ? target.thread_id : null;
  const thread = useTaskDestination(destinationId);
  const conversationTitle = thread.data ? titleOfThread(thread.data) : null;
  const filter = useThreadMetadata(
    conversation !== destinationId ? conversation : null,
  );
  const filterTitle =
    conversation === destinationId
      ? conversationTitle
      : filter.data
        ? titleOfThread(filter.data)
        : null;
  useEffect(() => {
    if (newForm) return;
    setFormSource(null);
    setFormStart(null);
  }, [newForm]);
  const pause = usePauseScheduledTask({ showErrorToast: false });
  const resume = useResumeScheduledTask({ showErrorToast: false });
  const trigger = useTriggerScheduledTask({ showErrorToast: false });
  const remove = useDeleteScheduledTask({ showErrorToast: false });
  const pending =
    pause.isPending ||
    resume.isPending ||
    trigger.isPending ||
    remove.isPending;
  const off = scheduler.data && !scheduler.data.running;
  const upcoming = useComingTime()(task?.next_run_at);
  const canRun = scheduler.data?.state !== "unavailable";
  const missingTask = (
    <div className="mx-auto max-w-3xl space-y-3 px-4 py-5">
      <h2 ref={heading} tabIndex={-1} className="font-semibold">
        {copy.taskGone}
      </h2>
      <p>{copy.goneDetail}</p>
      <Button
        className="w-full min-[1024px]:w-auto"
        variant="outline"
        onClick={() => move({}, true)}
      >
        {copy.showAll}
      </Button>
    </div>
  );
  // One that is not among the person's own can be a synth's, also somebody else's.
  const ofSynth =
    synthTasks && !!taskId && !task && !newForm && (!!from || !!query.data);
  // Coming from a synth's page there is no list to stand beside.
  const alone = ofSynth && !!from;
  const listFailed = query.isError && !task && !edited && !newForm && !ofSynth;
  const showDetail = Boolean(taskId && !newForm && !editForm && !listFailed);
  const problem = refusal?.taskId === taskId ? refusal : null;

  useDocumentTitle(t.sidebar.scheduledTasks, t.pages.appName);

  useEffect(() => {
    if (!params.has("thread_id")) return;
    window.history.replaceState(
      null,
      "",
      scheduleAddress({
        task: taskId,
        conversation,
        form: newForm ? "new" : editForm ? "edit" : undefined,
        notice: notice ?? undefined,
      }),
    );
  }, [params, taskId, conversation, editForm, newForm, notice]);

  useEffect(() => {
    if (
      !task?.id ||
      notices.isFetching ||
      !notices.isSuccess ||
      acknowledged.current === task.id
    )
      return;
    acknowledged.current = task.id;
    const found = notices.data.find((item) => item.task_id === task.id);
    if (found) acknowledge.mutate(found);
  }, [
    task?.id,
    notices.isFetching,
    notices.isSuccess,
    notices.data,
    acknowledge,
  ]);

  useLayoutEffect(() => {
    const onPopState = () => {
      if (location.pathname !== address) return;
      const choice = new URLSearchParams(location.search);
      // A picker can close without leaving the form. Keep its return focus.
      if (choice.get("new") === "1" || choice.get("edit") === "1") return;
      if (!choice.has("task") && !choice.has("task_id")) {
        nextFocus.current = "opener";
      } else {
        nextFocus.current = "heading";
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useLayoutEffect(() => {
    if (notice && task?.id && !acknowledged.current && !nextFocus.current)
      nextFocus.current = "heading";
    const focus = nextFocus.current;
    const previous = previousTaskId.current;
    if (taskId) previousTaskId.current = taskId;
    const row = previous
      ? document.querySelector<HTMLButtonElement>(
          `[data-testid="scheduled-task-item-${CSS.escape(previous)}"]`,
        )
      : null;
    const target =
      focus === "heading"
        ? heading.current
        : focus === "open"
          ? focusOpen.current
          : focus === "resume"
            ? focusResume.current
            : focus === "status"
              ? focusStatus.current
              : focus === "opener"
                ? opener.current?.isConnected
                  ? opener.current
                  : (row ?? listHeading.current)
                : focus
                  ? listHeading.current
                  : null;
    if (!target || (target instanceof HTMLButtonElement && target.disabled))
      return;
    if (focus === "opener" && listScroll.current)
      listScroll.current.scrollTop = listPosition.current;
    target.focus({
      preventScroll:
        focus !== "open" && focus !== "resume" && focus !== "status",
    });
    if (document.activeElement === target) nextFocus.current = null;
  });

  useLayoutEffect(() => {
    if (problem) refusalRef.current?.focus();
    if (menu === "delete") cancel.current?.focus({ preventScroll: true });
  }, [problem, menu]);

  function move(selection: Selection, replace = false) {
    const href = scheduleAddress(selection);
    if (replace) {
      window.history.replaceState(
        { scheduledTaskStep: Boolean(window.history.state?.scheduledTaskStep) },
        "",
        href,
      );
    } else {
      window.history.pushState({ scheduledTaskStep: true }, "", href);
    }
  }

  function openTask(taskToOpen: AnyTask, element: HTMLButtonElement) {
    opener.current = element;
    listPosition.current = listScroll.current?.scrollTop ?? 0;
    setRefusal(null);
    setOutcome(null);
    // The page of a synth's task takes the focus itself, once it was read.
    nextFocus.current = isSynthTask(taskToOpen) ? null : "heading";
    acknowledged.current = null;
    move({ task: taskToOpen.id, conversation });
  }

  const formBack = useRef<((action?: () => void) => void) | null>(null);
  function choose(item: AnyTask, element: HTMLButtonElement) {
    const open = () => openTask(item, element);
    if (formBack.current) formBack.current(open);
    else open();
  }
  function leaveTime(replace = false) {
    if (!replace && window.history.state?.scheduledTaskStep)
      window.history.back();
    else move({ task: taskId, conversation, from }, true);
  }
  function back() {
    if (view && taskId) {
      const href = taskURL(taskId, from, ofSynth ? time : null);
      if (window.history.state?.assignmentParent === href)
        window.history.back();
      else window.history.replaceState(null, "", href);
      return;
    }
    if (time && ofSynth) {
      leaveTime();
      return;
    }
    if (window.history.state?.scheduledTaskStep) {
      window.history.back();
      return;
    }
    if (from && taskId && !editForm) {
      leaveFor(taskId);
      router.replace(synthURL(from, { tab: "work" }));
      return;
    }
    nextFocus.current = editForm ? "heading" : "list";
    move({ task: editForm ? taskId : null, conversation, from }, true);
  }
  // The browser's own way back to the page of the synth.
  // The router draws that page before a listener here would hear of it.
  useLayoutEffect(() => {
    if (!from || !taskId) return;
    return () => {
      if (
        location.pathname + location.search ===
        synthURL(from, { tab: "work" })
      )
        leaveFor(taskId);
    };
  }, [from, taskId]);

  function startForm(
    form: "new" | "edit",
    source?: ScheduledTask,
    start?: typeof formStart,
  ) {
    setReviewing(undefined);
    setFormSource(source ?? null);
    setFormStart(start ?? null);
    move({
      form,
      task: form === "edit" ? taskId : null,
      conversation,
      from: form === "edit" ? from : undefined,
    });
  }

  function saved(updated: ScheduledTask) {
    setReviewing(undefined);
    setOutcome({
      taskId: updated.id,
      message:
        editForm &&
        !(
          task?.schedule_type === "once" &&
          ["completed", "cancelled", "failed"].includes(task.status)
        )
          ? "saved"
          : "scheduled",
      optimistic: updated,
    });
    nextFocus.current = "heading";
    move({ task: updated.id, conversation }, true);
  }

  function given(made: Given) {
    if (made.kind === "own") saved(made.task);
    else router.replace(addressOf(made));
  }

  function afterMenuClose(next: () => void) {
    if (!menu) {
      next();
      return;
    }
    let popped = !window.history.state?.workspaceDialogLayers?.length;
    let restoredFocus = false;
    afterClose.current = () => {
      restoredFocus = true;
      if (popped) next();
    };
    if (!popped) {
      window.addEventListener(
        "popstate",
        () => {
          popped = true;
          if (restoredFocus) next();
        },
        { once: true },
      );
    }
    setMenu(null);
  }

  function act(action: Action) {
    afterMenuClose(() => sendAction(action));
  }

  function sendAction(action: Action) {
    if (!task || pending) return;
    const id = task.id;
    setRefusal(null);
    const onError = (error: Error) => {
      setRefusal({ taskId: id, action, error });
      if (error instanceof GatewayApiError && error.code === "task_not_found") {
        nextFocus.current = "heading";
      }
      if (
        error instanceof GatewayApiError &&
        ["task_changed", "task_not_found"].includes(error.code)
      ) {
        void query.refetch();
      }
    };
    switch (action) {
      case "pause":
        pause.mutate(id, {
          onError,
          onSuccess: (updated) => {
            nextFocus.current = "resume";
            setOutcome({ taskId: id, optimistic: updated });
          },
        });
        break;
      case "resume":
        resume.mutate(id, {
          onError,
          onSuccess: (updated) => {
            nextFocus.current = "status";
            setOutcome({ taskId: id, optimistic: updated });
          },
        });
        break;
      case "run":
        trigger.mutate(id, {
          onError,
          onSuccess: (result) => {
            nextFocus.current =
              result.thread_id && result.outcome !== "queued"
                ? "open"
                : "status";
            setOutcome({
              taskId: id,
              runThread: result.thread_id ?? null,
              manualAt: new Date().toISOString(),
              optimistic: {
                ...task,
                active_run_status:
                  result.outcome === "queued" ? "queued" : "running",
              },
            });
          },
        });
        break;
      case "delete":
        remove.mutate(id, {
          onError,
          onSuccess: () => {
            toast.success(copy.deleted(task.title));
            nextFocus.current = "list";
            move({ conversation }, true);
          },
        });
        break;
    }
  }

  const backTo =
    time && ofSynth
      ? taskPageTranslations(locale).task
      : view || (editForm && ofSynth)
        ? (ofSynths?.find(({ id }) => id === taskId)?.name ??
          taskPageTranslations(locale).theTask)
        : editForm && task
          ? task.title
          : alone
            ? texts.tasks
            : t.sidebar.scheduledTasks;
  // At the limit the sentence about it stands in its place.
  const start = (className?: string) =>
    synthTasks && atLimit ? null : (
      <Button
        className={cn(
          synthTasks && "h-auto shrink whitespace-normal",
          className,
        )}
        disabled={off === true || atLimit === true}
        aria-describedby={
          off ? "scheduler-status" : quotaText ? "schedule-limit" : undefined
        }
        onClick={() => startForm("new")}
      >
        <PlusIcon aria-hidden />
        {synthTasks ? taskFormTranslations(locale).newScheduled : copy.newTask}
      </Button>
    );
  const moreMenu = task && menu && (
    <Dialog open onOpenChange={(open) => !open && setMenu(null)}>
      <DialogContent
        returnFocus={more}
        className="overflow-y-auto"
        onCloseAutoFocus={() => {
          const finish = afterClose.current;
          afterClose.current = null;
          if (finish) queueMicrotask(finish);
        }}
      >
        <DialogHeader>
          <DialogTitle>
            {menu === "delete" ? copy.deleteTitle : copy.more}
          </DialogTitle>
        </DialogHeader>
        {menu === "delete" ? (
          <>
            <DialogDescription asChild>
              <div className="space-y-2 wrap-anywhere">
                <p className="text-foreground font-semibold">{task.title}</p>
                <p>{copy.deleteHint}</p>
                {taskState(task) === "waiting" && <p>{copy.deleteWaiting}</p>}
              </div>
            </DialogDescription>
            <DialogFooter>
              <Button
                ref={cancel}
                variant="outline"
                onClick={() => setMenu(null)}
              >
                {t.common.cancel}
              </Button>
              <Button
                variant="destructive"
                disabled={pending}
                onClick={() => act("delete")}
              >
                {t.common.delete}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <div className="grid gap-1">
            {canRun &&
              taskState(task) !== "finished" &&
              taskState(task) !== "waiting" &&
              taskState(task) !== "running" && (
                <MenuAction
                  icon={PlayIcon}
                  label={copy.runNow}
                  hint={copy.runNowHint}
                  onClick={() => act("run")}
                />
              )}
            {(task.status === "enabled" || taskState(task) === "running") && (
              <MenuAction
                icon={PauseIcon}
                label={t.scheduledTasks.actions.pause}
                hint={
                  taskState(task) === "running"
                    ? copy.afterFinish
                    : copy.pausedDetail
                }
                disabled={taskState(task) === "running"}
                onClick={() => act("pause")}
              />
            )}
            {task.status === "paused" &&
              taskState(task) !== "schedulePause" && (
                <MenuAction
                  icon={PlayIcon}
                  label={t.scheduledTasks.actions.resume}
                  hint={atLimit ? copy.resumeMoreLimit(quota.count) : undefined}
                  disabled={Boolean(atLimit)}
                  onClick={() => act("resume")}
                />
              )}
            <MenuAction
              icon={CopyIcon}
              label={copy.makeCopy}
              hint={
                task.status === "completed"
                  ? copy.copyFinishedHint
                  : copy.copyHint
              }
              onClick={() => afterMenuClose(() => startForm("new", task))}
            />
            <div className="border-t pt-1">
              <MenuAction
                icon={Trash2Icon}
                label={copy.deleteAction}
                hint={
                  taskState(task) === "running" ? copy.afterFinish : undefined
                }
                disabled={taskState(task) === "running"}
                destructive
                onClick={() => setMenu("delete")}
              />
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );

  return (
    // Large text takes the room the second column needs, also on a wide screen.
    <WorkspaceContainer className="@container/tasks h-full min-h-0">
      <header
        data-theme-part="bar"
        className={cn(
          "flex min-h-14 shrink-0 items-center justify-between gap-2 border-b px-3",
          synthTasks && "flex-wrap py-1",
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          <SidebarTrigger />
          {(showDetail || newForm || editForm) && (
            <Button
              variant="ghost"
              onClick={() => (formBack.current ? formBack.current() : back())}
              className={cn(
                "min-w-0 shrink",
                // The list stands beside it; from a history the page itself leads back.
                ((showDetail && !alone) || view) &&
                  "@min-[30rem]/tasks:min-[1024px]:hidden",
              )}
            >
              <ChevronLeftIcon aria-hidden />
              <span className="truncate">{backTo}</span>
            </Button>
          )}
          <span
            data-theme-heading=""
            className={cn(
              "font-semibold",
              newForm || editForm || alone
                ? "sr-only"
                : showDetail
                  ? "sr-only @min-[30rem]/tasks:min-[1024px]:not-sr-only"
                  : undefined,
            )}
          >
            {t.sidebar.scheduledTasks}
          </span>
        </div>
        {!newForm &&
          !editForm &&
          !alone &&
          start("hidden @min-[30rem]/tasks:min-[1024px]:inline-flex")}
      </header>
      <div
        className={cn(
          "grid min-h-0 flex-1",
          !alone &&
            "@min-[30rem]/tasks:min-[1024px]:grid-cols-[minmax(0,400px)_minmax(0,1fr)]",
        )}
      >
        <div
          ref={listScroll}
          className={cn(
            "min-h-0 overflow-y-auto overscroll-contain p-4 @min-[30rem]/tasks:min-[1024px]:border-r",
            (showDetail || newForm || (editForm && !listFailed)) &&
              "hidden @min-[30rem]/tasks:min-[1024px]:block",
            alone && "@min-[30rem]/tasks:min-[1024px]:hidden",
          )}
        >
          <h1
            ref={listHeadingRef}
            tabIndex={-1}
            data-scheduled-tasks-heading
            className="mb-4 text-xl font-semibold @min-[30rem]/tasks:min-[1024px]:mb-6"
          >
            {t.sidebar.scheduledTasks}
          </h1>
          {listed ? (
            <div className="mb-3 @min-[30rem]/tasks:min-[1024px]:hidden">
              {start("w-full")}
            </div>
          ) : null}
          {off && (
            <div id="scheduler-status" className="mb-3">
              <SchedulerNotice state={scheduler.data} />
            </div>
          )}
          {quotaText && (
            <p
              id="schedule-limit"
              className={cn(
                "mb-3 text-sm",
                synthTasks && "flex gap-2 rounded-xl bg-amber-500/10 p-4",
              )}
            >
              {synthTasks && (
                <TriangleAlertIcon className="size-5 shrink-0" aria-hidden />
              )}
              {quotaText}
            </p>
          )}
          {conversation && filterTitle && (
            <div className="bg-accent mb-3 space-y-1 rounded-lg p-3 text-sm">
              <p>{copy.filtered(filterTitle)}</p>
              <Button
                variant="link"
                className="px-0"
                onClick={() => move({}, true)}
              >
                {copy.showAll}
              </Button>
            </div>
          )}
          {query.isPending ? (
            <div className="space-y-2" role="status" aria-label={copy.loading}>
              {Array.from({ length: 5 }, (_, index) => (
                <div
                  key={index}
                  className="flex min-h-[60px] items-center gap-3 border-b py-2"
                >
                  <span className="bg-muted size-9 shrink-0 animate-pulse rounded-lg" />
                  <span className="grid grow gap-2">
                    <span className="bg-muted h-2.5 w-2/3 animate-pulse rounded" />
                    <span className="bg-muted h-2 w-2/5 animate-pulse rounded" />
                  </span>
                </div>
              ))}
            </div>
          ) : query.isError ? (
            <div
              data-testid="scheduled-task-load-error"
              role="status"
              className="border-bad/40 bg-bad-bg space-y-2 rounded-lg border p-3"
            >
              <p className="flex gap-2">
                <TriangleAlertIcon
                  className="text-bad mt-0.5 size-4 shrink-0"
                  aria-hidden
                />
                {copy.loadFailed}
              </p>
              <Button
                variant="outline"
                onClick={() => {
                  if (listFailed)
                    nextFocus.current = taskId ? "heading" : "list";
                  void query.refetch();
                }}
              >
                {copy.retry}
              </Button>
            </div>
          ) : listed ? (
            <ScheduledTaskList
              tasks={own ?? []}
              synthTasks={ofSynths}
              onOpenSynthTask={choose}
              selected={taskId}
              selectedOverview={overview}
              onOpen={choose}
              quota={quota}
              schedulerRunning={!off}
            />
          ) : (
            <div className="space-y-3 py-4">
              <h2 className="font-semibold">
                {conversation ? copy.emptyFilteredTitle : copy.emptyTitle}
              </h2>
              <p className="text-muted-foreground text-sm">
                {conversation
                  ? copy.emptyFiltered
                  : (synthTasks ? texts : copy).empty(t.pages.appName)}
              </p>
              {!newForm && !editForm && start()}
            </div>
          )}
          {hasSynth && !conversation && query.data && (
            <p className="text-muted-foreground mt-5 text-sm">
              {texts.elsewhere}
            </p>
          )}
        </div>
        {!listFailed && (newForm || editForm || suspended) && (
          <div
            hidden={suspended}
            className="@min-[30rem]/tasks:min-[1024px]:bg-background min-h-0 min-w-0 overflow-auto"
          >
            {editForm &&
              !task &&
              !edited &&
              (query.isPending ? (
                <p role="status">{t.common.loading}</p>
              ) : synthTasks && taskId ? (
                <EditSynthTask
                  id={taskId}
                  missing={missingTask}
                  cancel={back}
                  backRef={formBack}
                  onGiven={back}
                />
              ) : (
                missingTask
              ))}
            {synthTasks && (newForm || edited) ? (
              <TaskForm
                key={newForm ? (formSource?.id ?? "new") : taskId}
                scheduled
                {...(newForm || !edited
                  ? {
                      start: formSource
                        ? copyOf({ kind: "own", task: formSource })
                        : (formStart?.start ?? {
                            who: null,
                            when: "repeats",
                            conversation: conversation ?? undefined,
                          }),
                      synth: formSource ? undefined : formStart?.synth,
                    }
                  : {
                      editing: { kind: "own", task: edited },
                      missing: !task,
                    })}
                suspended={suspended}
                conversationTitle={
                  target?.thread_id ? conversationTitle : filterTitle
                }
                cancel={back}
                backRef={formBack}
                onGiven={given}
                showAll={() => move({}, true)}
                showCurrent={() => {
                  setReviewing(taskId ?? undefined);
                  void query.refetch();
                  move({ task: taskId, conversation });
                }}
              />
            ) : (
              (newForm || task) && (
                <div className="mx-auto h-full max-w-2xl">
                  <ScheduledTaskForm
                    key={
                      editForm || suspended ? taskId : (formSource?.id ?? "new")
                    }
                    editing={editForm || suspended ? (task ?? null) : null}
                    source={newForm ? formSource : null}
                    cancel={back}
                    suspended={suspended}
                    backRef={formBack}
                    administrator={administrator}
                    provider={provider}
                    conversationTitle={
                      target?.thread_id ? conversationTitle : filterTitle
                    }
                    showAll={() => move({}, true)}
                    showCurrent={() => {
                      setReviewing(taskId ?? undefined);
                      void query.refetch();
                      move({ task: taskId, conversation });
                    }}
                    conversation={conversation}
                    onSaved={saved}
                  />
                </div>
              )
            )}
          </div>
        )}
        {!newForm && !editForm && !listFailed && (
          <div
            className={cn(
              "@min-[30rem]/tasks:min-[1024px]:bg-background min-h-0 min-w-0",
              !showDetail && "hidden @min-[30rem]/tasks:min-[1024px]:block",
            )}
          >
            <div className="@container h-full">
              {!taskId ? (
                !query.isPending && !query.isError && listed ? (
                  // Large text beside the list can leave no room for a word.
                  <p className="text-muted-foreground hidden h-full place-items-center p-4 text-center @min-[8rem]:grid">
                    {copy.choose}
                  </p>
                ) : null
              ) : ofSynth ? (
                <SynthTaskPage
                  key={taskId}
                  id={taskId}
                  from={from}
                  view={view}
                  time={time}
                  openTime={(time) =>
                    move({ task: taskId, conversation, from, time })
                  }
                  leaveTime={leaveTime}
                  missing={missingTask}
                  back={back}
                  edit={() => startForm("edit")}
                  startNew={(start, synth) =>
                    startForm("new", undefined, { start, synth })
                  }
                  schedulerNotice={
                    off && <SchedulerNotice details state={scheduler.data} />
                  }
                  canRun={canRun}
                  resumeLimit={atLimit ? quotaText : null}
                />
              ) : query.isPending && !task ? null : !task ||
                !overview ||
                (problem?.error instanceof GatewayApiError &&
                  problem.error.code === "task_not_found") ? (
                missingTask
              ) : (
                <ScheduledTaskDetails
                  key={task.id}
                  arranged={synthTasks ? { focusOpen } : undefined}
                  task={task}
                  overview={overview}
                  history={history}
                  heading={heading}
                  focusStatus={focusStatus}
                  administrator={administrator}
                  provider={provider}
                  conversationTitle={
                    thread.isPending ? undefined : conversationTitle
                  }
                  titleFailed={thread.isError}
                  historyPending={runs.isPending}
                  retryHistory={
                    runs.isError && !runs.isFetchNextPageError
                      ? () => void runs.refetch()
                      : undefined
                  }
                  olderFailed={runs.isFetchNextPageError}
                  hasOlder={runs.hasNextPage}
                  showOlder={() => void runs.fetchNextPage()}
                  manualStartedAt={currentOutcome?.manualAt}
                  stateOverride={
                    currentOutcome?.message === "saved" ? (
                      <p>{copy.saved}</p>
                    ) : currentOutcome?.message === "scheduled" && upcoming ? (
                      <p role="status">
                        {copy.scheduled(
                          taskTimeFormat(task, locale, copy).when(upcoming),
                        )}
                      </p>
                    ) : undefined
                  }
                  schedulerNotice={
                    off && (
                      <SchedulerNotice details state={scheduler.data}>
                        {canRun &&
                          !overview.review &&
                          taskState(task) !== "finished" &&
                          taskState(task) !== "running" &&
                          taskState(task) !== "waiting" && (
                            <Button
                              variant="outline"
                              disabled={pending}
                              onClick={() => act("run")}
                            >
                              {copy.runNow}
                            </Button>
                          )}
                      </SchedulerNotice>
                    )
                  }
                  actions={
                    currentOutcome?.message === "scheduled" &&
                    !overview.review &&
                    canRun &&
                    !off ? (
                      <Button disabled={pending} onClick={() => act("run")}>
                        {copy.runNow}
                      </Button>
                    ) : (
                      <TaskOverviewActions
                        overview={overview}
                        arranged={synthTasks}
                        shownBelow={
                          synthTasks ? newestAnswer(history)?.thread_id : null
                        }
                        runId={
                          currentOutcome?.runThread ??
                          history.find((row) => row.status === "running")
                            ?.thread_id ??
                          task.last_thread_id
                        }
                        schedulerAllows={canRun && !off}
                        actionPending={pending}
                        focusOpen={focusOpen}
                        focusResume={focusResume}
                        resumeLimit={
                          atLimit
                            ? copy.resumeLimit(quota.count, quota.limit)
                            : null
                        }
                        activate={(action) => {
                          if (action === "edit") startForm("edit");
                          else if (action === "again") startForm("edit");
                          else if (action === "copy") startForm("new", task);
                          else act(action);
                        }}
                      />
                    )
                  }
                  refusal={
                    problem && (
                      <Refusal
                        noticeRef={refusalRef}
                        error={problem.error}
                        provider={provider}
                        administrator={administrator}
                        retry={() => act(problem.action)}
                      />
                    )
                  }
                  footer={
                    <footer
                      className={
                        synthTasks
                          ? TASK_FOOT
                          : "bg-background grid shrink-0 grid-cols-2 justify-end gap-2 border-t px-4 py-2 min-[1024px]:flex [&>button]:min-[1024px]:min-w-32"
                      }
                    >
                      <Button
                        variant="outline"
                        disabled={taskState(task) === "running"}
                        onClick={() => {
                          if (taskState(task) === "finished")
                            startForm("new", task);
                          else startForm("edit");
                        }}
                      >
                        {taskState(task) === "finished" ? (
                          <>
                            <CopyIcon aria-hidden />
                            {copy.makeCopy}
                          </>
                        ) : (
                          <>
                            <PencilIcon aria-hidden />
                            {t.scheduledTasks.actions.edit}
                          </>
                        )}
                      </Button>
                      <Button
                        ref={more}
                        onClick={() => setMenu("more")}
                        variant="outline"
                      >
                        <EllipsisIcon aria-hidden />
                        {copy.more}
                      </Button>
                    </footer>
                  }
                />
              )}
            </div>
          </div>
        )}
      </div>
      {moreMenu}
    </WorkspaceContainer>
  );
}
