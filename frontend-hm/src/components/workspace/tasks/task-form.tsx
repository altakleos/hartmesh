"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDownIcon, ChevronRightIcon } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import { Refusal } from "@/components/workspace/scheduled-task-refusal";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
import { operationID, type InstanceApiError } from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { pausedRefusal } from "@/core/agent-instances/refusals";
import {
  getSynthDefinition,
  type SynthView,
} from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { giveTask, type Given } from "@/core/synth-tasks/api";
import {
  blankTask,
  detailsFilled,
  problems,
  requestOf,
  reviewed,
  SYNTH_WORDS,
  whenOf,
  type TaskDraft,
  type TaskRequest,
} from "@/core/synth-tasks/form";
import { isRefused, whyRefused } from "@/core/synth-tasks/refusals";
import { readTelegramInstances } from "@/core/telegram-bots/instance-reads";
import {
  buildComposerDraftKey,
  getSessionComposerDraftStorage,
  readComposerDraft,
  writeComposerDraft,
} from "@/core/threads/composer-draft";

import { FieldError } from "./field-error";
import { TaskDetailsFields } from "./task-details-fields";
import { TaskWhen } from "./task-when";
import { TaskWho } from "./task-who";

const NOBODY = { name: "", access: "owner", owner_id: "" } as const;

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
  start,
  synth,
  conversationTitle,
  cancel,
  backRef,
  onGiven,
}: {
  /** Opened where the scheduled tasks are, not at a synth. */
  scheduled?: boolean;
  start: Parameters<typeof blankTask>[0];
  /** The synth it was opened at. */
  synth?: SynthView;
  conversationTitle?: string | null;
  cancel: () => void;
  backRef: React.RefObject<((action?: () => void) => void) | null>;
  onGiven: (given: Given) => void;
}) {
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

  const [initial] = useState(() => blankTask(start));
  const [draft, setDraft] = useState(initial);
  const [dirty, setDirty] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [previewing, setPreviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<InstanceApiError>();
  // Its answer was lost. Only this one is sent again, and nothing changes it meanwhile.
  const [lost, setLost] = useState<{
    request: TaskRequest;
    operation: string;
  }>();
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
  const found = problems(draft, gone ? undefined : doer);
  const why = refused && whyRefused(refused, t, copy, reader, gone);
  const [open, setOpen] = useState(() => detailsFilled(initial, synth ?? null));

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
    setDraft((current) => ({ ...current, ...part }));
    setDirty(true);
    setRefused(undefined);
  }

  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);
  useDialogOpen({
    open: dirty && !leave,
    onOpenChange: (next) => {
      if (!next) setLeave({});
    },
  });
  useLayoutEffect(() => {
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
  }, [dirty, guard, cancel, backRef]);
  function exit(action: () => void) {
    if (dirty && !leave)
      closeWorkspaceDialogThen(() => setDirty(false), action);
    else action();
  }

  const sending = useRef(false);
  async function send(job: NonNullable<typeof lost>) {
    if (sending.current) return;
    sending.current = true;
    const signal = capture();
    setBusy(true);
    setRefused(undefined);
    try {
      const given = await giveTask(job.request, job.operation, signal);
      if (signal.aborted) return;
      for (const key of ["scheduled-tasks", "synth-tasks", "agent-work"])
        void client.invalidateQueries({ queryKey: [key] });
      exit(() => onGiven(given));
    } catch (error) {
      if (signal.aborted) return;
      if (!isRefused(error)) {
        setLost(job);
        return;
      }
      setLost(undefined);
      // Who can do it may have changed, and the sentence says how it is now.
      if (job.request.kind !== "own") await query.refetch();
      if (signal.aborted) return;
      setRefused(error);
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
    void send({
      request: requestOf(draft, doer, policy),
      operation: operationID(),
    });
  });
  const shown = lost ?? refused;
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
    setRefused(undefined);
    if (found.done || found.conversation) setOpen(true);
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
      : attempt > 0 && reader && found.who
        ? found.who === "gone"
          ? copy.gone(reader.name)
          : found.who === "ownerless"
            ? t.synths.refusals.ownerless(reader.name)
            : pausedRefusal(t, reader)
        : undefined;
  const refusal = (place: NonNullable<typeof why>["at"]) =>
    why?.at === place &&
    (why.schedule ? (
      <Refusal
        form
        noticeRef={notice}
        error={why.schedule}
        administrator={administrator}
        provider={administrator ? (providerName ?? undefined) : undefined}
        retry={() => root.current?.requestSubmit()}
      />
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
        className="grid min-w-0 flex-1 auto-rows-max grid-cols-1 gap-5 px-4 py-5 [&_:is(input,select,textarea,button)]:scroll-mb-24"
      >
        <h1
          ref={heading}
          data-scheduled-tasks-heading
          tabIndex={-1}
          className="text-xl font-semibold outline-none"
        >
          {scheduled ? copy.newScheduled : copy.newTask}
        </h1>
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
          // Without the brief nothing is promised.
          reviewed={
            definition.isPending
              ? undefined
              : definition.isSuccess && reviewed(draft, doer, policy)
          }
          error={whoError}
          choose={(who) => change({ who })}
        />
        <TaskWhen
          when={when}
          doer={doer}
          reviewed={reviewed(draft, doer, policy)}
          same={draft.same}
          initial={initial.schedule}
          submitted={attempt > 0}
          refusal={refusal("when")}
          choose={(next) => change({ when: next })}
          onSchedule={setSchedule}
          onPreviewPending={setPreviewing}
          onDirty={() => change({})}
          startChat={startChat}
        />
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
            className={
              detailsOpen ? "grid min-w-0 grid-cols-1 gap-5" : undefined
            }
          >
            <TaskDetailsFields
              draft={draft}
              doer={doer}
              policy={policy}
              doneError={tooLong(found.done)}
              filesError={why?.at === "files" ? why.text : undefined}
              conversationMissing={attempt > 0 && !!found.conversation}
              conversationTitle={conversationTitle}
              conversationRefusal={refusal("conversation")}
              change={change}
            />
          </div>
        </div>
        {refusal("save")}
      </fieldset>
      {lost && !busy && (
        <div
          ref={notice}
          tabIndex={-1}
          role="alert"
          className="border-bad/40 bg-bad-bg mx-4 mb-5 rounded-lg border p-3 wrap-anywhere"
        >
          {pages.unconfirmed}
        </div>
      )}
      <div className="bg-background sticky bottom-0 grid grid-cols-2 gap-2 border-t p-3 lg:flex lg:justify-end lg:px-4 lg:[&>button]:min-w-32">
        <Button
          type="button"
          variant="outline"
          onClick={() => backRef.current?.()}
        >
          {editor.cancel}
        </Button>
        <Button type="submit" aria-busy={busy || (previewing && !now)}>
          {busy
            ? now
              ? t.common.loading
              : editor.saving
            : lost
              ? editor.retry
              : now
                ? copy.start
                : editor.schedule}
        </Button>
      </div>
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
                {now ? pages.leaveTitle : editor.leaveNew}
              </DialogTitle>
              <DialogDescription>{editor.discardNew}</DialogDescription>
            </DialogHeader>
            <div className="grid grid-cols-2 gap-2">
              <Button
                ref={keep}
                type="button"
                variant="outline"
                onClick={() => setLeave(undefined)}
              >
                {editor.keep}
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
                {editor.leave}
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </form>
  );
}
