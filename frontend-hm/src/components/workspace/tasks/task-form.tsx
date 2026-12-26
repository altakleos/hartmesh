"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDownIcon,
  ChevronRightIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  closeWorkspaceDialogThen,
  useDialogOpen,
} from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { FootBar } from "@/components/workspace/channels/guide-parts";
import {
  restoredText,
  storeAssignmentText,
} from "@/components/workspace/instances/assignment-page-form";
import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import { Refusal } from "@/components/workspace/scheduled-task-refusal";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
import {
  getWork,
  operationID,
  type InstanceApiError,
} from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { refusedFile, pausedRefusal } from "@/core/agent-instances/refusals";
import {
  getSynthDefinition,
  type SynthView,
} from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  getSynthTask,
  giveTask,
  turnSwitch,
  type Given,
  type SwitchOf,
} from "@/core/synth-tasks/api";
import {
  blankTask,
  changeOf,
  detailsFilled,
  draftOf,
  isOver,
  problems,
  requestOf,
  reviewed,
  SYNTH_WORDS,
  whenOf,
  type Basis,
  type TaskDraft,
  type TaskRequest,
} from "@/core/synth-tasks/form";
import { rememberWhy } from "@/core/synth-tasks/given";
import { CHANGED, isRefused, whyRefused } from "@/core/synth-tasks/refusals";
import { readTelegramInstances } from "@/core/telegram-bots/instance-reads";
import {
  buildComposerDraftKey,
  getSessionComposerDraftStorage,
  readComposerDraft,
  writeComposerDraft,
} from "@/core/threads/composer-draft";
import { cn } from "@/lib/utils";

import { FieldError } from "./field-error";
import { TaskDetailsFields } from "./task-details-fields";
import { AskToOpen } from "./task-open";
import { TaskWhen } from "./task-when";
import { TaskWho } from "./task-who";

const NOBODY = { name: "", access: "owner", owner_id: "" } as const;

/** Whose switch the reader may turn, of a task that exists. */
function switchOf(basis?: Basis): SwitchOf | null {
  if (!basis || basis.kind === "own") return null;
  const task = basis.kind === "timed" ? basis.task : basis.record;
  if (!task.mine || typeof task.open_to_everyone !== "boolean") return null;
  return basis.kind === "timed"
    ? { task: task.id }
    : { instance: basis.record.instance_id, work: task.id };
}

/** The task as the server has it now. */
async function readNow(basis: Basis, signal: AbortSignal): Promise<Basis> {
  switch (basis.kind) {
    case "timed":
      return {
        kind: "timed",
        task: await getSynthTask(basis.task.id, signal),
      };
    case "work": {
      const { instance_id, id } = basis.record;
      return { kind: "work", record: await getWork(instance_id, id, signal) };
    }
    default:
      return basis;
  }
}

function revisionsOf(basis: Basis): Record<string, number> {
  switch (basis.kind) {
    case "timed":
      return { revision: basis.task.revision };
    case "work":
      return {
        expected_revision: basis.record.revision,
        expected_assignment_revision: basis.record.assignment_revision,
      };
    default:
      return {};
  }
}

function Warning({ children }: { children: React.ReactNode }) {
  return (
    <p className="flex gap-2 rounded-xl bg-amber-500/10 p-4 wrap-anywhere">
      <TriangleAlertIcon className="size-5 shrink-0" aria-hidden />
      {children}
    </p>
  );
}

/** Saved without a change. */
function asItWas(basis: Basis): Given {
  switch (basis.kind) {
    case "own":
      return basis;
    case "work":
      return { kind: "work", work: basis.record };
    default:
      return {
        kind: "timed",
        task: { id: basis.task.id, instance_id: basis.task.synth.id },
      };
  }
}

/** Every synth the person can give work to, with those that cannot take any now. */
function useDoers() {
  const { user } = useAuth();
  const feature = useAgentInstances();
  const may = ["agents:read", "agents:write", "runs:create"].every((right) =>
    hasCeiling(user?.permissions, right),
  );
  const { locale } = useI18n();
  const query = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "task-doers",
    ],
    queryFn: ({ signal }) => readTelegramInstances(signal),
    enabled: !!user && may && feature.known && feature.enabled,
    retry: false,
  });
  const synths = useMemo(
    () =>
      (query.data ?? [])
        .filter(({ status }) => status === "active" || status === "suspended")
        .sort(
          (a, b) =>
            a.name.localeCompare(b.name, locale) || a.id.localeCompare(b.id),
        ),
    [query.data, locale],
  );
  return { synths, query };
}

export function TaskForm({
  scheduled = false,
  windowed = false,
  suspended = false,
  missing = false,
  synth,
  draftKey,
  conversationTitle,
  cancel,
  backRef,
  onGiven,
  showCurrent,
  showAll,
  ...opened
}: {
  /** Opened where the scheduled tasks are, not at a synth. */
  scheduled?: boolean;
  /** Stands in a window, which it names. */
  windowed?: boolean;
  /** Out of sight, while the task is looked at as it is now. */
  suspended?: boolean;
  /** The task that is changed cannot be read any more. */
  missing?: boolean;
  /** The synth it was opened at, or that does the task. */
  synth?: SynthView;
  /** Under this name the browser keeps the words of a new task until it was given. */
  draftKey?: string;
  conversationTitle?: string | null;
  cancel: () => void;
  backRef: React.RefObject<((action?: () => void) => void) | null>;
  onGiven: (given: Given) => void;
  /** For a task that changed or went away meanwhile. */
  showCurrent?: () => void;
  showAll?: () => void;
} & (
  | { start: Parameters<typeof blankTask>[0]; editing?: undefined }
  | { editing: Basis; start?: undefined }
)) {
  const { t, locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const editor = t.scheduledTasks.editor;
  const pages = assignmentPagesTranslations(locale);
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const { providerName } = useBranding();
  const client = useQueryClient();
  const router = useRouter();
  const guard = useWorkspaceNavigationGuard();
  const capture = useSpaceActionSignal();
  const id = useId();

  // The task may be read again meanwhile. What was changed is told from here.
  const [basis, setBasis] = useState(opened.editing);
  const over = !!basis && isOver(basis);
  const [kept] = useState(() => (basis ? undefined : restoredText(draftKey)));
  const [initial] = useState(() =>
    opened.editing
      ? draftOf(opened.editing)
      : blankTask({
          ...opened.start,
          ...(kept && { words: kept.objective, done: kept.criteria }),
        }),
  );
  const [draft, setDraft] = useState(initial);
  const [dirty, setDirty] = useState(!!kept);
  // Whether the times are chosen here, and not those the task had.
  const [timed, setTimed] = useState(over);
  // Read after somebody else changed the task, so that the next try is not refused, too.
  const newer = useRef<Record<string, number>>({});
  const [attempt, setAttempt] = useState(0);
  const [previewing, setPreviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<InstanceApiError>();
  // Told instead of a refusal, where more is known than that it was refused.
  const [told, setTold] = useState<string>();
  // Its answer was lost. Only this one is sent again, and nothing changes it meanwhile.
  const [lost, setLost] = useState<{
    /** Null when only the switch of a task was turned. */
    request: TaskRequest | null;
    operation: string;
    /** How its switch is to stand, when the reader has it. */
    open?: boolean;
  }>();
  const [asking, setAsking] = useState(false);
  const control = useRef<HTMLButtonElement>(null);
  const theSwitch = switchOf(basis);
  // How the switch stands on the server, as far as the form was told.
  const [stored, setStored] = useState(initial.open);
  const [leave, setLeave] = useState<{
    destination?: string;
    action?: () => void;
  }>();

  const { synths, query } = useDoers();
  const last = useRef<SynthView | null>(synth ?? null);
  const listed = synths.find((entry) => entry.id === draft.who);
  if (listed) last.current = listed;
  const doer = draft.who
    ? (listed ?? (last.current?.id === draft.who ? last.current : null))
    : null;
  const gone = !!doer && query.isSuccess && !listed;
  const definition = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      doer?.id,
      "definition",
      doer?.definition_revision,
      doer?.access,
    ],
    queryFn: ({ signal }) => getSynthDefinition(doer!.id, signal),
    enabled: !!doer,
    retry: false,
  });
  const policy = definition.data?.settings.work_policy as
    | WorkPolicy
    | undefined;
  const as = useRefusalReader(doer ?? NOBODY);
  const reader = doer ? as : null;
  const when = whenOf(draft, doer);
  // Whoever is chosen and not known is never the assistant.
  const unknown = !!draft.who && !doer;
  const found = problems(draft, gone || unknown ? undefined : doer, basis);
  const answer = told
    ? { at: "save" as const, text: told }
    : refused &&
      whyRefused(
        refused,
        t,
        copy,
        reader,
        gone,
        doer ? refusedFile(draft.beside[doer.id]?.files, doer.home_id) : "",
      );
  const why: ReturnType<typeof whyRefused> | undefined =
    (missing && answer?.schedule?.code !== "task_not_found") ||
    // Its synth is there, so it is the task that was not found.
    (basis && refused?.status === 404 && answer?.at === "save" && answer.text)
      ? { at: "save", text: copy.missing }
      : answer;
  const priority = basis?.kind === "work" ? basis.record.priority : undefined;
  const [open, setOpen] = useState(
    () =>
      detailsFilled(initial, synth ?? null) ||
      !!initial.due ||
      (priority ?? "normal") !== "normal",
  );

  const root = useRef<HTMLFormElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const notice = useRef<HTMLDivElement>(null);
  const keep = useRef<HTMLButtonElement>(null);

  const setSchedule = useCallback(
    (schedule: TaskDraft["schedule"]) =>
      setDraft((current) => ({ ...current, schedule })),
    [],
  );
  function change(part: Partial<TaskDraft>) {
    const { words, done } = { ...draft, ...part };
    storeAssignmentText(draftKey, { objective: words, criteria: done });
    setDraft((current) => ({ ...current, ...part }));
    setDirty(true);
    forget();
  }
  function forget() {
    setRefused(undefined);
    setTold(undefined);
  }

  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);
  useDialogOpen({
    open: dirty && !leave && !suspended,
    onOpenChange: (next) => {
      if (!next) setLeave({});
    },
  });
  useLayoutEffect(() => {
    if (suspended) return;
    backRef.current = (action = cancel) => {
      // A window stays until its request was answered.
      if (windowed && busy) return;
      if (dirty) setLeave({ action });
      else action();
    };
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
  }, [dirty, guard, cancel, backRef, suspended, windowed, busy]);
  function exit(action: () => void) {
    storeAssignmentText(draftKey);
    if (dirty && !leave)
      closeWorkspaceDialogThen(() => setDirty(false), action);
    else action();
  }

  // A lost answer can have made the task, and a later refusal does not say so.
  // The same request therefore always goes out as the same operation.
  const operations = useRef(new Map<string, string>());
  function operationOf(request: TaskRequest) {
    const key = JSON.stringify(request);
    const operation = operations.current.get(key) ?? operationID();
    operations.current.set(key, operation);
    return operation;
  }
  // What is stored already when only the switch behind it was refused.
  const saved = useRef<{ operation: string; given: Given }>(undefined);
  /**
   * It is closed before anything new is in it, and opened only when all is.
   * Null, with nothing sent, when it was opened or closed elsewhere and the
   * person did not know.
   */
  async function store(job: NonNullable<typeof lost>, signal: AbortSignal) {
    let now = stored;
    if (theSwitch) {
      // Its revision does not tell of the switch, so the switch is looked at.
      const task = await readNow(basis!, signal);
      now = switchOf(task) ? draftOf(task).open : stored;
      if (now !== stored && now !== job.open) {
        setStored(now);
        setDraft((current) => ({ ...current, open: now }));
        setTold(now ? copy.openedMeanwhile : copy.closedMeanwhile);
        return null;
      }
    }
    if (theSwitch && now && !job.open)
      await turnSwitch(theSwitch, false, signal);
    if (theSwitch) setStored(!!now && !!job.open);
    if (job.request && saved.current?.operation !== job.operation)
      saved.current = {
        operation: job.operation,
        given: await giveTask(job.request, job.operation, signal),
      };
    if (theSwitch && !now && job.open)
      await turnSwitch(theSwitch, true, signal);
    return job.request ? saved.current!.given : asItWas(basis!);
  }
  function readAgain() {
    for (const key of [
      "scheduled-tasks",
      "synth-tasks",
      "agent-work",
      "attention",
    ])
      void client.invalidateQueries({ queryKey: [key] });
  }
  const sending = useRef(false);
  async function send(job: NonNullable<typeof lost>) {
    if (sending.current) return;
    sending.current = true;
    const signal = capture();
    setBusy(true);
    forget();
    try {
      const given = await store(job, signal);
      if (signal.aborted) return;
      if (!given) {
        setLost(undefined);
        readAgain();
        return;
      }
      rememberWhy(given);
      readAgain();
      exit(() => onGiven(given));
    } catch (error) {
      if (signal.aborted) return;
      // One half can be stored though the other was not.
      if (job.open !== undefined) readAgain();
      // Then only opening it is left, and leaving loses nothing that was changed.
      const kept =
        !!job.open &&
        !!saved.current &&
        (!job.request || saved.current.operation === job.operation);
      if (kept) setDirty(false);
      if (!isRefused(error)) {
        setLost(job);
        return;
      }
      setLost(undefined);
      // Who can do it may have changed, and the sentence says how it is now.
      if (!["own", "change-own"].includes(job.request?.kind ?? ""))
        await query.refetch();
      const now =
        basis && (kept || CHANGED.has(error.reason ?? ""))
          ? await readNow(basis, signal).catch(() => null)
          : null;
      if (signal.aborted) return;
      if (now && !kept) newer.current = revisionsOf(now);
      if (now && kept) {
        // What is changed from here on is a change of what was just saved.
        newer.current = {};
        setBasis(now);
        setTimed(false);
      }
      if (kept) setTold(copy.savedNotOpen);
      else setRefused(error);
    } finally {
      sending.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }

  const handled = useRef(0);
  useLayoutEffect(() => {
    if (!attempt || attempt === handled.current) return;
    const invalid = [
      ...(root.current?.querySelectorAll<HTMLElement>(
        '[aria-invalid="true"],[data-invalid="true"]',
      ) ?? []),
    ].find((field) => !field.closest("[hidden]"));
    // Wait while the server reads a custom schedule.
    if (!invalid && when !== "now" && previewing && !leave) return;
    handled.current = attempt;
    if (leave) return;
    if (invalid) {
      invalid.focus();
      return;
    }
    const request = basis
      ? changeOf(draft, basis, timed)
      : requestOf(draft, doer, policy);
    const wanted = theSwitch ? !!draft.open : undefined;
    if (request) {
      Object.assign(request.body, newer.current);
      void send({ request, operation: operationOf(request), open: wanted });
    } else if (theSwitch && draft.open !== stored)
      void send({ request: null, operation: "", open: wanted });
    else if (basis) exit(() => onGiven(asItWas(basis)));
  });
  const shown = lost ?? refused ?? told;
  useLayoutEffect(() => {
    if (!shown || busy) return;
    const field = root.current?.querySelector<HTMLElement>(
      '[aria-invalid="true"],[data-invalid="true"]',
    );
    const target =
      why?.text && why.at !== "save" ? field : (notice.current ?? field);
    target?.focus();
    target?.scrollIntoView?.({ block: "center" });
    // The place is found once, when the answer comes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, busy]);

  function submit() {
    if (busy) return;
    if (lost) {
      void send(lost);
      return;
    }
    if (missing) {
      notice.current?.focus();
      notice.current?.scrollIntoView?.({ block: "center" });
      return;
    }
    forget();
    if (found.done || found.conversation || found.files) setOpen(true);
    setAttempt((count) => count + 1);
  }

  function startChat() {
    const words = draft.words.trim();
    if (words) {
      const storage = getSessionComposerDraftStorage();
      const key = buildComposerDraftKey({
        userId: user?.id ?? "anonymous",
        threadId: "new",
      });
      const before = readComposerDraft(storage, key);
      writeComposerDraft(storage, key, {
        skillName: before?.skillName ?? null,
        // What waits in the new chat already is not written over.
        text:
          before?.text && !before.text.includes(words)
            ? `${before.text}\n\n${words}`
            : (before?.text ?? "") || words,
      });
    }
    exit(() => router.push("/workspace/chats/new"));
  }

  const tooLong = (problem?: string) =>
    problem === "long" && doer
      ? copy.tooLong(
          doer.name,
          new Intl.NumberFormat(locale).format(SYNTH_WORDS),
        )
      : undefined;
  const wordsError =
    tooLong(found.words) ??
    (attempt > 0 && found.words === "empty" ? copy.needWords : undefined);
  const whoError =
    why?.at === "who"
      ? why.text
      : unknown && attempt > 0
        ? query.isPending && query.fetchStatus !== "idle"
          ? t.common.loading
          : t.agentInstances.notFound
        : (attempt > 0 || missing) && reader && found.who
          ? found.who === "gone"
            ? copy.gone(reader.name)
            : found.who === "ownerless"
              ? t.synths.refusals.ownerless(reader.name)
              : pausedRefusal(t, reader)
          : undefined;
  const filesError =
    why?.at === "files"
      ? why.text
      : attempt > 0 && found.files
        ? found.files === "now"
          ? copy.filesNow
          : copy.filesHidden
        : undefined;
  const refusal = (place: NonNullable<typeof why>["at"]) =>
    why?.at === place &&
    (why.schedule ? (
      <div>
        <Refusal
          form
          noticeRef={notice}
          error={why.schedule}
          administrator={administrator}
          provider={administrator ? (providerName ?? undefined) : undefined}
          retry={() => root.current?.requestSubmit()}
        />
        {why.schedule.code === "task_changed" && showCurrent && (
          <Button type="button" variant="outline" onClick={showCurrent}>
            {editor.current}
          </Button>
        )}
        {why.schedule.code === "task_not_found" && showAll && (
          <Button type="button" variant="outline" onClick={() => exit(showAll)}>
            {scheduledTaskOverviewTranslations(locale).showAll}
          </Button>
        )}
      </div>
    ) : (
      place === "save" && (
        <div
          ref={notice}
          tabIndex={-1}
          role="alert"
          className="border-bad/40 bg-bad-bg rounded-lg border p-3 wrap-anywhere"
        >
          {why.text}
        </div>
      )
    ));
  const detailsOpen = open || why?.at === "files" || why?.at === "conversation";
  const now = when === "now";
  const starts = now && !basis;
  // As it stands now, for what saving would end.
  const record =
    opened.editing?.kind === "work" ? opened.editing.record : undefined;
  // A result that waits for review is asked about, too, but is no question.
  const asks =
    record?.status !== "submitted" &&
    (!!record?.human_input_request_id ||
      (!!record?.blocker && !record.blocker.resolution));
  const works =
    !!record?.attempt &&
    ["starting", "running"].includes(record.attempt.status);
  const bounded =
    basis?.kind === "own" &&
    (!!basis.task.goal_objective ||
      !!basis.task.stop_condition ||
      !!basis.task.end_at ||
      basis.task.max_runs != null);
  const title = (
    <h1
      ref={heading}
      data-scheduled-tasks-heading
      data-assignment-heading
      tabIndex={-1}
      className="text-xl font-semibold outline-none"
    >
      {over
        ? editor.again
        : basis
          ? editor.edit
          : scheduled
            ? copy.newScheduled
            : copy.newTask}
    </h1>
  );
  return (
    <form
      ref={root}
      noValidate
      className="mx-auto flex min-h-full w-full max-w-2xl min-w-0 flex-col"
      data-testid="task-form"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <fieldset
        disabled={busy || !!lost}
        className="grid min-w-0 flex-1 auto-rows-max grid-cols-1 gap-5 px-4 py-5"
      >
        {windowed ? <DialogTitle asChild>{title}</DialogTitle> : title}
        {kept && <p role="status">{pages.restoredText}</p>}
        {works && <Warning>{pages.editWorking(reader?.name ?? "")}</Warning>}
        {asks && <Warning>{pages.editQuestion}</Warning>}
        {draft.name !== undefined && (
          <div className="grid min-w-0 gap-1.5">
            <label className="font-semibold" htmlFor={`${id}-name`}>
              {editor.name}
            </label>
            <Input
              id={`${id}-name`}
              value={draft.name}
              maxLength={basis?.kind === "timed" ? 200 : undefined}
              onChange={(event) => change({ name: event.target.value })}
              aria-required
              aria-invalid={attempt > 0 && !!found.name}
              aria-describedby={
                attempt > 0 && found.name ? `${id}-name-error` : undefined
              }
            />
            <FieldError id={`${id}-name-error`}>
              {attempt > 0 && found.name && editor.needName}
            </FieldError>
          </div>
        )}
        <div className="grid min-w-0 gap-1.5">
          <label className="font-semibold" htmlFor={`${id}-words`}>
            {copy.what}
          </label>
          <Textarea
            id={`${id}-words`}
            className="min-h-26"
            value={draft.words}
            placeholder={copy.example}
            onChange={(event) => change({ words: event.target.value })}
            aria-required
            aria-invalid={!!wordsError}
            aria-describedby={wordsError ? `${id}-words-error` : undefined}
          />
          <FieldError id={`${id}-words-error`}>{wordsError}</FieldError>
        </div>
        <TaskWho
          who={draft.who}
          doer={doer}
          synths={synths}
          fixed={!!basis}
          error={whoError}
          open={basis ? draft.open : !!draft.open}
          // With another synth it would be opened to other people.
          choose={(who) => change({ who, open: false })}
          // One that others can open already asks nothing when it stays so.
          turn={
            basis && !theSwitch
              ? undefined
              : (open) =>
                  basis && open && !stored ? setAsking(true) : change({ open })
          }
          control={control}
        />
        {!record && (
          <TaskWhen
            when={when}
            doer={doer}
            reviewed={reviewed(draft, doer, policy)}
            same={draft.same}
            initial={initial.schedule}
            // Times that were not touched are not sent, so they can lie behind.
            submitted={attempt > 0 && (!basis || timed)}
            refusal={refusal("when")}
            choose={(next) => {
              setTimed(true);
              change({ when: next });
            }}
            onSchedule={setSchedule}
            onPreviewPending={setPreviewing}
            onDirty={() => {
              setTimed(true);
              change({});
            }}
            startChat={basis ? undefined : startChat}
          />
        )}
        {bounded && <p>{editor.bounds}</p>}
        <div className="grid min-w-0 grid-cols-1 gap-4">
          <button
            type="button"
            className="control-target -ml-1 flex items-center gap-2 justify-self-start rounded-md px-1 font-semibold"
            aria-expanded={detailsOpen}
            aria-controls={`${id}-details`}
            onClick={() => setOpen(!detailsOpen)}
          >
            {detailsOpen ? (
              <ChevronDownIcon aria-hidden className="size-4" />
            ) : (
              <ChevronRightIcon aria-hidden className="size-4" />
            )}
            {copy.details}
          </button>
          <div
            id={`${id}-details`}
            hidden={!detailsOpen}
            data-task-details
            className={
              detailsOpen ? "grid min-w-0 grid-cols-1 gap-5" : undefined
            }
          >
            <TaskDetailsFields
              draft={draft}
              doer={doer}
              policy={policy}
              doneError={tooLong(found.done)}
              filesError={filesError}
              priority={priority}
              conversationMissing={attempt > 0 && !!found.conversation}
              conversationTitle={conversationTitle}
              conversationRefusal={refusal("conversation")}
              change={change}
            />
          </div>
        </div>
        {!lost && refusal("save")}
      </fieldset>
      {lost && !busy && (
        <div
          ref={notice}
          tabIndex={-1}
          role="alert"
          className="border-bad/40 bg-bad-bg mx-4 mb-5 rounded-lg border p-3 wrap-anywhere"
        >
          {basis ? pages.commandUnconfirmed : pages.unconfirmed}
        </div>
      )}
      <FootBar
        className={cn(
          "bottom-0 m-0 grid grid-cols-2 p-3 md:mx-0 md:flex md:flex-row md:items-stretch md:justify-end md:px-4 md:[&>button]:min-w-32",
          windowed ? "bg-surface" : "bg-background",
        )}
      >
        <Button
          type="button"
          variant="outline"
          onClick={() => backRef.current?.()}
        >
          {editor.cancel}
        </Button>
        <Button type="submit" aria-busy={busy || (previewing && !now)}>
          {busy
            ? starts
              ? t.common.loading
              : editor.saving
            : lost
              ? editor.retry
              : starts
                ? copy.start
                : basis && !over
                  ? editor.save
                  : editor.schedule}
        </Button>
      </FootBar>
      {asking && doer && (
        <AskToOpen
          synth={doer}
          returnFocus={control}
          close={() => setAsking(false)}
          confirm={() => {
            setAsking(false);
            change({ open: true });
          }}
        />
      )}
      {leave && (
        <Dialog
          open
          historyEntry={false}
          onOpenChange={(next) => {
            if (!next) setLeave(undefined);
          }}
        >
          <DialogContent
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              keep.current?.focus();
            }}
          >
            <DialogHeader>
              <DialogTitle>
                {basis
                  ? editor.leaveEdit
                  : now
                    ? pages.leaveTitle
                    : editor.leaveNew}
              </DialogTitle>
            </DialogHeader>
            {/* Below the title, which stays while the rest is scrolled. */}
            <DialogDescription>
              {basis && initial.open && !stored
                ? copy.discardClosed
                : basis
                  ? editor.discardEdit
                  : editor.discardNew}
            </DialogDescription>
            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,6.5rem),1fr))] gap-2">
              <Button
                ref={keep}
                type="button"
                variant="outline"
                className="h-auto whitespace-normal"
                onClick={() => setLeave(undefined)}
              >
                {editor.keep}
              </Button>
              <Button
                type="button"
                variant="outline"
                className="text-bad"
                onClick={() => {
                  storeAssignmentText(draftKey);
                  if (leave.destination) router.push(leave.destination);
                  else (leave.action ?? cancel)();
                }}
              >
                {editor.leave}
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </form>
  );
}
