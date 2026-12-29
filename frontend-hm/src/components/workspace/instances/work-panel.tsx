"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Info, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AssignmentRefresh } from "@/components/workspace/instances/assignment-refresh";
import {
  usePersonName,
  usePersonNames,
} from "@/components/workspace/person-name";
import { TaskForm } from "@/components/workspace/tasks/task-form";
import {
  AskEveryone,
  openness,
  TaskSwitch,
  useTurning,
} from "@/components/workspace/tasks/task-open";
import { useKept } from "@/components/workspace/tasks/use-kept";
import { useTold, type Page } from "@/core/acts/told";
import {
  synthURL,
  type AssignmentView,
} from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { assignmentTime, dayText } from "@/core/agent-instances/dates";
import {
  readRefusal,
  takeRefusal,
  type Refusal,
} from "@/core/agent-instances/errors";
import {
  hasCeiling,
  type AgentBlock,
} from "@/core/agent-instances/presentation";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import {
  assignmentTitle,
  holderOf,
} from "@/core/agent-instances/work-presentation";
import type { WorkPolicy } from "@/core/agents/types";
import { markRead, type InputRequest } from "@/core/attention/api";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features";
import { useSynthTasks } from "@/core/features/hooks";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { taskPageTranslations } from "@/core/i18n/locales/task-page";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import type { Given } from "@/core/synth-tasks/api";
import { copyOf, fromSuggestion } from "@/core/synth-tasks/form";
import { addressOf } from "@/core/synth-tasks/given";
import {
  useOthersPage,
  useOthersTasks,
  useTaskOf,
} from "@/core/synth-tasks/hooks";
import { taskURL } from "@/core/tasks/state";
import { takeRow } from "@/core/tasks/way-back";
import { pathOfThread } from "@/core/threads/utils";
import { useOneColumn } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { AreaFiles } from "./area-files";
import { AssignmentAction } from "./assignment-action";
import { AssignmentHistory } from "./assignment-history";
import { AssignmentList } from "./assignment-list";
import {
  AssignmentPageForm,
  storeAssignmentText,
} from "./assignment-page-form";
import {
  AssignmentQuestion,
  AssignmentQuestionsHistory,
  useAssignmentQuestion,
  questionResponses,
} from "./assignment-questions";
import { AssignmentResponseForm, writeDraft } from "./assignment-response-form";
import { useSubmission } from "./assignment-submission";
import { OthersTaskDetail, useOthersTitle } from "./others-task";
import { useRefusalReader } from "./refusal-reader";
import { SourceField } from "./source-field";
import { useAssignmentList } from "./use-assignment-list";
import {
  activationBlock,
  WorkActivation,
  WorkActivationRefusal,
} from "./work-activation";
import { WorkAttemptBox, type TimeOfTask } from "./work-attempt-box";
import { WorkSources as Sources } from "./work-sources";

/** The page of the task around its newest work: it says the words, and changes and withdraws the whole. */
export interface AroundWork {
  ended: TimeOfTask | null;
  /** Comes again, so that the next time takes the place of this one. */
  repeats: boolean;
  withdrawn: boolean;
  edit: () => void;
  /** A new task in the words that the synth suggested on the assignment ``work``. */
  suggest: (words: string, work: string) => void;
  /** Where its files, its conversation and its history stand, when not right below it. */
  besides?: HTMLElement | null;
}

interface Props {
  /** One assignment by itself, without the list. */
  attention?: {
    href: string;
    request?: InputRequest;
    notice?: string;
    task?: AroundWork;
  };
  instance: SynthDetail;
  unavailable?: AgentBlock | null;
  policy?: WorkPolicy | null;
  canRead: boolean;
  canWrite: boolean;
  lifecyclePending: boolean;
  canActivate?: boolean;
  canStop?: boolean;
  initialWork?: string | null;
  view?: AssignmentView | null;
  /** A new task is to come again. */
  newRepeats?: boolean;
  lifecycleOperations?: api.LifecycleOperation[];
}
/** What came of the newest act on the assignments: a sentence, a refused start, or the same request once more. */
interface Outcome {
  error?: string;
  start?: { refusal: Refusal; action: string; combined?: boolean };
  retry?: Pending;
}
/**
 * Whether the page shows what was asked for. A start that is only reserved may
 * still need its retry. An edit is never told from somebody else's, so it is
 * asked for again; the server answers the same request as it did before.
 */
function shows(intent: Pending, lost: boolean, before?: string | null) {
  return ({ record }: Page & { record?: api.WorkRecord }) => {
    if (!record || intent.kind === "delegate") return false;
    if (intent.kind === "command" && intent.body.action === "reconcile_attempt")
      return (
        !unresolved(record) || record.attempt?.id !== intent.body.attempt_id
      );
    if (intent.kind === "command")
      return intent.body.action === "cancel"
        ? record.status === "cancelled"
        : intent.body.action === "reopen"
          ? ["open", "blocked"].includes(record.status)
          : intent.body.action === "reconcile_mandate" &&
            !record.needs_mandate_reconciliation;
    const { attempt } = record;
    if (!attempt) return false;
    if (!lost && unresolved(record)) return true;
    return (
      ["running", "stopping"].includes(attempt.status) ||
      (!unresolved(record) &&
        (attempt.activation_id === intent.body.operation_id ||
          (before !== undefined && attempt.id !== before)))
    );
  };
}

type Pending =
  | {
      kind: "delegate";
      draftKey?: string;
      body: api.WorkAssignment & { operation_id: string };
    }
  | { kind: "command"; work: string; body: api.WorkCommand }
  | {
      kind: "activate";
      combined?: boolean;
      work: string;
      body: api.WorkActivation;
    };

/** The place of an assignment that does not exist yet. */
const NEW = "new";

function unresolved(record: api.WorkRecord) {
  return (
    !!record.attempt &&
    ["starting", "running", "stopping", "uncertain"].includes(
      record.attempt.status,
    )
  );
}

export function WorkPanel(props: Props) {
  const { user } = useAuth();
  // Identity and permission changes retire every draft, query and pending action.
  return (
    <WorkControls
      key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}:${props.instance.id}:${props.instance.access}:${props.canRead}:${props.canWrite}:${props.canActivate}:${props.canStop}`}
      {...props}
    />
  );
}

function WorkControls({
  attention,
  instance,
  policy,
  canRead,
  canWrite,
  lifecyclePending,
  canActivate = false,
  canStop = false,
  initialWork,
  view,
  newRepeats = false,
  lifecycleOperations = [],
  unavailable,
}: Props) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const pages = assignmentPagesTranslations(locale);
  const lists = taskListsTranslations(locale);
  const baseReader = useRefusalReader(instance);
  const ownerSubject = usePersonName(instance.owner_id ?? "", "sentence");
  const reader = { ...baseReader, ownerSubject: ownerSubject ?? undefined };
  const branding = useBranding();
  const client = useQueryClient();
  const router = useRouter();
  const account = useFileActionLifetime();
  const captureSignal = useSpaceActionSignal();
  const inspect = canRead;
  const collaborate = inspect && canWrite;

  const narrow = useOneColumn();
  const task = attention?.task;
  const taskForm = useSynthTasks();
  const formBack = useRef<((action?: () => void) => void) | null>(null);
  const container = useRef<HTMLElement>(null);
  const detailPane = useRef<HTMLDivElement>(null);
  const returnTo = useRef<string | null>(null);
  const listPosition = useRef<{ id?: string; top: number } | null>(null);
  const isList = !attention;
  // The page of the task says so while it goes, which is after this is drawn.
  useLayoutEffect(() => {
    const id = isList ? takeRow() : null;
    if (!id) return;
    returnTo.current = id;
    listPosition.current = { id, top: 0 };
  }, [isList]);
  const focusedView = useRef<string | null>(null);
  const [newFormParent, setNewFormParent] = useState<string | null>(null);
  const selected =
    initialWork && /^[0-9a-f]{32}$/.test(initialWork) ? initialWork : null;

  function scrollContainer() {
    return container.current?.closest<HTMLElement>(
      "[data-synth-detail-scroll]",
    );
  }

  const listHref = synthURL(instance.id, { tab: "work" });
  function select(work: string, replace = false) {
    if (work === selected && !replace) return;
    const href =
      attention?.href ?? synthURL(instance.id, { tab: "work", work });
    if (replace) {
      window.history.replaceState(
        { assignmentParent: window.history.state?.assignmentParent },
        "",
        href,
      );
    } else {
      listPosition.current = {
        id: work,
        top: scrollContainer()?.scrollTop ?? 0,
      };
      window.history.pushState({ assignmentParent: listHref }, "", href);
    }
  }

  function create(statement?: string, copy?: api.WorkRecord) {
    if (pending?.kind !== "delegate")
      setSuggested(
        copy
          ? { statement: "", source: `copy:${copy.id}`, copy }
          : statement && selected
            ? { statement, source: selected }
            : undefined,
      );
    if (!selected)
      listPosition.current = { top: scrollContainer()?.scrollTop ?? 0 };
    const parent = selected
      ? synthURL(instance.id, { tab: "work", work: selected })
      : listHref;
    setNewFormParent(parent);
    window.history.pushState(
      { assignmentParent: parent },
      "",
      synthURL(instance.id, { tab: "work", assignment: "new" }),
    );
  }

  function leaveForm(href: string) {
    if (href === window.history.state?.assignmentParent) window.history.back();
    else router.replace(href, { scroll: false });
    tellOutcome(null);
    setSuggested(undefined);
  }
  const [suggested, setSuggested] = useState<{
    statement: string;
    source: string;
    copy?: api.WorkRecord;
  }>();
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [editRetry, setEditRetry] = useState<{
    work: string;
    revision: number;
  }>();
  const createKey = user?.id
    ? JSON.stringify([
        "new-assignment",
        user.id,
        instance.id,
        suggested?.source,
      ])
    : undefined;
  const [formVersion, setFormVersion] = useState(0);
  const [saved, setSaved] = useState<{ id: string; message: string } | null>(
    null,
  );
  const key = [
    "agent-work",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance.id,
    instance.access,
  ];
  const records = useAssignmentList(key, instance.id, inspect, taskForm);
  const othersKey = [...key, "others"];
  const others = useOthersTasks(
    othersKey,
    instance.id,
    inspect && taskForm && !attention && isOwner(instance),
  );
  const listPending = records.isPending || others.isLoading;
  const otherTasks = others.data?.pages.flatMap(({ tasks }) => tasks);
  const listedOther = otherTasks?.find(({ id }) => id === selected);
  const detail = useQuery({
    queryKey: [...key, "record", selected],
    queryFn: ({ signal }) =>
      readAccessible(api.getWork(instance.id, selected!, signal)),
    enabled: inspect && !!selected,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    // While it is in the list of other people's, the answer stays the same.
    refetchInterval: ({ state: { data } }) =>
      data === null && listedOther ? false : 3000,
  });
  const outcome = useTold<Outcome, Page & { record?: api.WorkRecord }>(
    {
      of: view === "new" ? NEW : (selected ?? NEW),
      general: view === "new" || !selected,
      attempt: detail.data?.attempt?.id,
      over: ["completed", "cancelled"].includes(detail.data?.status ?? ""),
      record: detail.data ?? undefined,
    },
    { busy },
  );
  const { said, tell: tellOutcome } = outcome;
  const {
    error = null,
    start: refusedStart,
    retry: pending = null,
  } = said ?? {};
  // Back and Forward can revisit a form while a different action is unconfirmed.
  // Only the form that issued a submission may offer that submission again.
  const canOpenNew = !pending || pending.kind === "delegate";
  const creating = view === "new" && canOpenNew;
  const refusal = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (error && refusal.current) {
      refusal.current.focus();
      refusal.current.scrollIntoView?.({ block: "center" });
    }
  }, [error]);
  // A task that went away meanwhile was in the same hands before.
  const known = useKept(selected, detail.data);
  // It leaves the list when it ends. What was open stays there, and says less.
  const knownOther = useKept(selected, listedOther);
  const other = detail.data === null ? (listedOther ?? knownOther) : undefined;
  const othersTitle = useOthersTitle(other);
  // An address can name one of a page that nobody asked for yet.
  const elsewhere = !other && detail.data === null && others.hasNextPage;
  const onPage = useOthersPage(instance.id, selected, elsewhere);
  const loadedPages = others.data?.pages.length ?? 0;
  const further =
    elsewhere && onPage.data != null && loadedPages <= onPage.data;
  const searching =
    !other &&
    detail.data === null &&
    (others.isLoading || (elsewhere && onPage.data === undefined) || further);
  const { fetchNextPage: nextOthers } = others;
  const loadFurther = further && !others.isFetching && !others.isError;
  useEffect(() => {
    if (loadFurther) void nextOthers();
  }, [loadFurther, loadedPages, nextOthers]);
  const whose = detail.data ?? known;
  const held = whose && holderOf(whose, reader.owner !== null);
  const heldBy = usePersonName(held ?? "", true);
  const heldBySubject = usePersonName(held ?? "", "sentence");
  const mine = whose?.mine;
  // Without the switch a task is in the hands of the synth's owner.
  const manage =
    collaborate && (mine === undefined ? isOwner(instance) : !!mine);
  const holder =
    mine === undefined
      ? reader
      : {
          name: instance.name,
          isOwner: !!mine,
          owner: held === null ? null : (heldBy ?? "…"),
          ownerSubject: heldBySubject ?? undefined,
        };
  const editing =
    view === "edit" &&
    manage &&
    (!pending ||
      (pending.kind === "command" &&
        pending.body.action === "edit" &&
        pending.work === initialWork));
  // What a task made at a set time is read on the task's page, or at that time.
  const source = taskForm && !attention ? detail.data?.task : undefined;
  const sourceHref =
    source &&
    taskURL(source.id, instance.id, source.time) +
      (view === "history" || view === "close" ? `&assignment=${view}` : "");
  useEffect(() => {
    if (sourceHref) router.replace(sourceHref);
  }, [sourceHref, router]);
  // Read the addressed version once per visit, even when a poll changes it.
  const opened = useRef<string | null>(null);
  const target = attention?.request;
  const id = detail.data?.human_input_request_id;
  const questionAtOpen = useAssignmentQuestion(key, target ? null : id);
  const question = target ?? questionAtOpen.data;
  useEffect(() => {
    if (!selected) {
      opened.current = null;
      return;
    }
    if (!detail.data || opened.current === selected) return;
    if (!target && id && question?.id !== id) return;
    opened.current = selected;
    if (
      question &&
      (target || question.state !== "closed") &&
      question.read_revision < question.revision
    ) {
      void markRead(question.id, question.revision).catch(() => undefined);
    }
  }, [selected, detail.data, id, question, target]);
  const ofTask = useTaskOf(instance, view || task ? null : detail.data);
  const { repeats = false, withdrawn = false } = task ?? ofTask ?? {};
  const edited = useKept(taskForm && editing ? selected : null, detail.data);
  const editingRecord = editing ? (detail.data ?? edited) : undefined;
  const closing =
    view === "close" &&
    manage &&
    !!selected &&
    detail.data?.attempt?.status === "uncertain";
  const showingHistory = view === "history" && selected !== null && !other;
  const form = creating || !!editingRecord;
  const detailHref =
    attention?.href ??
    (selected
      ? synthURL(instance.id, { tab: "work", work: selected })
      : listHref);
  const pageKey = closing
    ? "close:" + selected
    : creating
      ? "new"
      : showingHistory
        ? `history:${selected}`
        : editingRecord
          ? `edit:${selected}`
          : (selected ?? (initialWork ? "missing" : null));
  const detailUnavailable =
    pageKey === "missing" || (detail.data === null && !other && !searching);
  const DetailHeading = narrow ? "h1" : "h2";
  const detailTitle = closing
    ? pages.closeManually
    : detailUnavailable
      ? pages.missing
      : detail.isLoadingError
        ? pages.detailLoadFailed
        : showingHistory
          ? copy.history
          : detail.data
            ? assignmentTitle(detail.data.objective)
            : (othersTitle ?? pages.assignment);
  useLayoutEffect(() => {
    const scroll = container.current?.closest<HTMLElement>(
      "[data-synth-detail-scroll]",
    );
    if (!pageKey) {
      focusedView.current = null;
      if (!listPosition.current || listPending) return;
      const { top, id } = listPosition.current;
      if (scroll) scroll.scrollTop = top;
      const row = id
        ? container.current?.querySelector<HTMLElement>(
            `[data-assignment-row="${id}"]`,
          )
        : null;
      (
        row ??
        container.current?.querySelector<HTMLElement>("[data-assignment-list]")
      )?.focus({ preventScroll: true });
      if (id === returnTo.current) row?.scrollIntoView?.({ block: "nearest" });
      listPosition.current = null;
      return;
    }
    if (focusedView.current === pageKey) return;
    const heading = detailPane.current?.querySelector<HTMLElement>(
      "[data-assignment-heading]",
    );
    if (!heading) return;
    if (scroll && (narrow || form || showingHistory || closing))
      scroll.scrollTop = 0;
    else if (scroll && detailPane.current) {
      const offset =
        detailPane.current.getBoundingClientRect().top -
        scroll.getBoundingClientRect().top;
      if (offset < 0) scroll.scrollTop += offset;
    }
    heading.focus({ preventScroll: true });
    focusedView.current = pageKey;
  }, [
    form,
    detail.data?.id,
    detail.isError,
    narrow,
    pageKey,
    listPending,
    showingHistory,
    closing,
  ]);
  // Its giver opened or closed the task that is shown, and what had the focus went.
  const isOther = !!other;
  const wasOther = useRef(isOther);
  useLayoutEffect(() => {
    if (wasOther.current === isOther) return;
    wasOther.current = isOther;
    if (pageKey && document.activeElement === document.body)
      detailPane.current
        ?.querySelector<HTMLElement>("[data-assignment-heading]")
        ?.focus({ preventScroll: true });
  }, [isOther, pageKey]);
  // It was given with "Now" a moment ago, and could not be started.
  useEffect(() => {
    const refusal = selected ? takeRefusal(selected) : null;
    if (selected && refusal)
      tellOutcome({
        of: selected,
        lost: false,
        wished: ({ record }) => !!record && unresolved(record),
        said: { start: { refusal, action: copy.activate } },
      });
  }, [selected, copy.activate, tellOutcome]);
  async function execute(intent: Pending) {
    const combined = intent.kind === "activate" && intent.combined;
    if (busyRef.current || !account.active) return;
    busyRef.current = true;
    const signal = captureSignal();
    setBusy(true);
    setSaved(null);
    const of = intent.kind === "delegate" ? NEW : intent.work;
    const before =
      detail.data?.id === of ? (detail.data.attempt?.id ?? null) : undefined;
    const tell = (said: Outcome, lost = false, attempt?: string | null) =>
      tellOutcome({
        of,
        lost,
        attempt,
        wished: shows(intent, lost, before),
        onOver: intent.kind === "command" && intent.body.action === "reopen",
        said,
      });
    tell({ retry: intent }, true);
    try {
      const result =
        intent.kind === "delegate"
          ? await api.delegateWork(instance.id, intent.body, signal)
          : intent.kind === "activate"
            ? await api.activateWork(
                instance.id,
                intent.work,
                intent.body,
                signal,
              )
            : await api.commandWork(
                instance.id,
                intent.work,
                intent.body,
                signal,
              );
      if (signal.aborted || !account.active) return;
      tellOutcome(null);
      const edited = intent.kind === "command" && intent.body.action === "edit";
      if (intent.kind === "delegate") storeAssignmentText(intent.draftKey);
      if (intent.kind === "delegate" || edited) {
        setSaved({
          id: result.id,
          message: edited ? pages.changesSaved : pages.saved,
        });
        client.setQueryData([...key, "record", result.id], result);
        if (edited && window.history.state?.assignmentParent === detailHref) {
          window.history.back();
        } else {
          select(result.id, true);
        }
      } else {
        if (
          intent.kind === "command" &&
          intent.body.action === "reconcile_mandate"
        )
          setSaved({ id: result.id, message: pages.confirmed });
        select(result.id, closing);
      }
      setSuggested(undefined);
      setFormVersion((value) => value + 1);
      void client.invalidateQueries({ queryKey: ["attention"] });
      await client.invalidateQueries({ queryKey: key });
      if (!edited && intent.kind !== "delegate")
        requestAnimationFrame(() =>
          document
            .querySelector<HTMLElement>("[data-assignment-status]")
            ?.focus(),
        );
    } catch (failure) {
      if (signal.aborted || !account.active) return;
      // A definite rejection permits correcting the draft. Unknown transport
      // outcomes retain the exact body/ID; never silently duplicate delegation.
      const definite =
        failure instanceof api.InstanceApiError &&
        failure.status >= 400 &&
        failure.status < 500;
      let observed: api.WorkRecord | null = null;
      let unreserved = false;
      if (definite && failure.reason === "work-changed" && !combined) {
        tell({ error: pages.stale });
        await client.invalidateQueries({ queryKey: key });
        if (
          !signal.aborted &&
          account.active &&
          intent.kind === "command" &&
          intent.body.action === "edit"
        ) {
          const latest = client.getQueryData<api.WorkRecord | null>([
            ...key,
            "record",
            intent.work,
          ]);
          if (latest)
            setEditRetry({ work: intent.work, revision: latest.revision });
        }
        return;
      }
      if (definite) {
        unreserved = intent.kind !== "activate";
        if (intent.kind === "activate") {
          try {
            const current = await api.getWork(instance.id, intent.work, signal);
            if (signal.aborted || !account.active) return;
            observed = current;
            client.setQueryData([...key, "record", intent.work], current);
            unreserved =
              current.attempt?.activation_id !== intent.body.operation_id;
          } catch {
            // A failed visibility check cannot prove that reservation did not commit.
          }
        }
        if (signal.aborted || !account.active) return;
      }
      if (definite && intent.kind === "activate" && observed) {
        if (unresolved(observed)) tellOutcome(null);
        else
          tell(
            {
              start: {
                combined,
                refusal: readRefusal(failure) ?? { extra: {} },
                action: observed.attempt ? copy.resume : copy.activate,
              },
            },
            false,
            observed.attempt?.id ?? null,
          );
      } else
        tell(
          {
            retry: unreserved ? undefined : intent,
            error:
              definite && intent.kind !== "activate"
                ? (synthRefusal(t, failure.reason, reader, {
                    file:
                      typeof failure.extra.path === "string"
                        ? (failure.extra.path.split("/").at(-1) ?? "")
                        : "",
                    extra: failure.extra,
                  }) ?? t.agentInstances.operationError)
                : intent.kind === "command"
                  ? pages.commandUnconfirmed
                  : copy.unconfirmed,
          },
          !unreserved,
        );
      if (definite) await client.invalidateQueries({ queryKey: key });
    } finally {
      busyRef.current = false;
      if (!signal.aborted && account.active) setBusy(false);
    }
  }
  function given(made: Given) {
    void client.invalidateQueries({ queryKey: ["attention"] });
    if (!("work" in made) || made.work.instance_id !== instance.id) {
      router.replace(
        made.kind === "timed"
          ? taskURL(made.task.id, instance.id)
          : addressOf(made),
      );
      return;
    }
    const { id } = made.work;
    client.setQueryData([...key, "record", id], made.work);
    if (made.kind === "work") setSaved({ id, message: pages.changesSaved });
    if (
      made.kind === "work" &&
      window.history.state?.assignmentParent === detailHref
    )
      window.history.back();
    else select(id, true);
    setSuggested(undefined);
  }
  const disabled = busy || pending !== null;
  const capacity = records.isError ? undefined : records.data?.capacity;
  let creationRefusal: string | null = null;
  if (
    unavailable?.reason === "operator-hold" ||
    instance.execution?.reason === "operator-hold"
  ) {
    creationRefusal = `${branding.providerLabel ? pages.heldBy(branding.providerLabel) : pages.held} ${pages.heldAnswers(instance.name)}`;
  } else if (instance.status !== "active") {
    const paused = taskForm ? lists : pages;
    creationRefusal = reader.isOwner
      ? paused.pausedOwner(instance.name)
      : paused.pausedReader(instance.name, reader.owner ?? t.people.unknown);
  } else if (lifecyclePending) {
    creationRefusal = t.agentInstances.pending(instance.name);
  }
  // The form brings its own margins, and its buttons stand at the foot of the page.
  const fills = form && taskForm && !attention;
  if (!inspect) return null;
  if (sourceHref) return <p role="status">{t.common.loading}</p>;
  return (
    <section
      ref={container}
      className={cn(
        "flex flex-col gap-3",
        fills && "grow [&>:not(:last-child)]:mt-4",
      )}
      aria-label={copy.title}
    >
      {detail.isRefetchError && !detailUnavailable ? (
        <AssignmentRefresh retry={() => void detail.refetch()} />
      ) : (records.isError ||
          (others.isError && !others.isFetchNextPageError)) &&
        !detailUnavailable &&
        (selected || records.data) ? (
        <AssignmentRefresh
          retry={() => {
            void records.refetch();
            if (others.isError) void others.refetch();
          }}
        />
      ) : null}
      {error && !form && (
        <p data-assignment-refusal ref={refusal} tabIndex={-1} role="alert">
          {error}
        </p>
      )}
      {refusedStart &&
        !refusedStart.combined &&
        !detailUnavailable &&
        detail.data && (
          <WorkActivationRefusal
            instance={instance}
            reader={reader}
            refusal={refusedStart.refusal}
            action={refusedStart.action}
            capacity={capacity}
          />
        )}
      {pending && !form && (
        <Button disabled={busy} onClick={() => void execute(pending)}>
          {pending.kind === "activate" && pending.combined
            ? copy.recoverActivation
            : copy.retry}
        </Button>
      )}
      {pending?.kind === "activate" && pending.combined && !busy && (
        <p>{copy.recoverActivationNote}</p>
      )}
      <div
        className={cn(
          "grid min-w-0 gap-6",
          fills && "grow",
          !attention &&
            !form &&
            !narrow &&
            "lg:grid-cols-[minmax(0,340px)_minmax(0,1fr)]",
        )}
      >
        {!attention && (
          <div
            className={cn(
              (form || (pageKey && narrow)) && "hidden",
              pageKey && "max-lg:hidden",
            )}
          >
            <AssignmentList
              reader={reader}
              tasks={taskForm ? (records.data?.tasks ?? []) : undefined}
              others={otherTasks}
              olderOthers={
                others.hasNextPage
                  ? {
                      show: () => void others.fetchNextPage(),
                      loading: others.isFetchingNextPage,
                      failed: others.isFetchNextPageError,
                    }
                  : undefined
              }
              openTask={(task) => router.push(taskURL(task.id, instance.id))}
              records={records.rows}
              loading={listPending}
              failed={!records.data}
              retry={() => void records.refetch()}
              canCreate={collaborate && canOpenNew}
              creationRefusal={creationRefusal}
              create={() => create()}
              selected={selected}
              select={select}
              finishedCount={records.data?.total ?? 0}
              olderFailed={!!records.data?.failed}
              loadingOlder={records.loadingOlder}
              showOlder={records.showOlder}
            />
          </div>
        )}
        <div
          ref={detailPane}
          className={cn("min-w-0 space-y-3", fills && "-mx-4 sm:-mx-6")}
        >
          {!form && saved?.id === selected && (
            <p
              role="status"
              className="flex items-center gap-2 rounded-xl bg-emerald-500/10 p-4"
            >
              <Check
                aria-hidden
                className="size-5 shrink-0 text-emerald-700 dark:text-emerald-300"
              />
              {saved.message}
            </p>
          )}
          {attention?.notice && !view && (
            <p
              role="status"
              className="bg-accent flex items-start gap-2 rounded-xl p-3 text-sm"
            >
              <Info aria-hidden className="text-primary size-5 shrink-0" />
              <span>{attention.notice}</span>
            </p>
          )}
          {!!pageKey && !form && !(task && !view) && (
            <DetailHeading
              data-assignment-heading
              tabIndex={-1}
              className="text-xl font-semibold wrap-anywhere outline-none"
            >
              {detailTitle}
            </DetailHeading>
          )}
          {form && taskForm ? (
            <TaskForm
              key={editingRecord?.id ?? formVersion}
              {...(editingRecord
                ? {
                    editing: { kind: "work", record: editingRecord },
                    missing: detail.data === null,
                  }
                : {
                    start: suggested?.copy
                      ? copyOf({ kind: "work", record: suggested.copy })
                      : {
                          who: instance.id,
                          when: newRepeats ? "repeats" : "now",
                          words: suggested?.statement ?? "",
                          ...(suggested?.statement
                            ? {
                                from: fromSuggestion(
                                  suggested.source,
                                  suggested.statement,
                                ),
                              }
                            : {}),
                        },
                  })}
              synth={instance}
              draftKey={editingRecord ? undefined : createKey}
              cancel={() =>
                leaveForm(
                  editingRecord ? detailHref : (newFormParent ?? listHref),
                )
              }
              backRef={formBack}
              onGiven={given}
            />
          ) : form ? (
            <div className="space-y-4">
              <h1
                data-assignment-heading
                tabIndex={-1}
                className="text-xl font-semibold outline-none"
              >
                {editingRecord ? pages.editAssignment : pages.newAssignment}
              </h1>
              <p className="text-muted-foreground wrap-anywhere">
                {pages.forSynth(instance.name)}
              </p>
              <AssignmentPageForm
                key={editingRecord?.id ?? formVersion}
                draftKey={
                  editingRecord
                    ? undefined
                    : pending?.kind === "delegate"
                      ? pending.draftKey
                      : createKey
                }
                resuming={
                  creating && pending?.kind === "delegate"
                    ? pending.body
                    : undefined
                }
                instance={instance}
                policy={policy}
                manager={manage}
                record={editingRecord}
                suggested={editingRecord ? undefined : suggested?.statement}
                suggestedFrom={
                  !editingRecord && suggested?.statement
                    ? suggested.source
                    : undefined
                }
                saving={busy}
                retry={pending ? () => void execute(pending) : undefined}
                error={error}
                cancelHref={
                  editingRecord ? detailHref : (newFormParent ?? listHref)
                }
                leave={leaveForm}
                submit={(assignment, basis) => {
                  if (basis) {
                    void execute({
                      kind: "command",
                      work: basis.id,
                      body: {
                        ...assignment,
                        action: "edit",
                        operation_id: api.operationID(),
                        expected_revision:
                          error === pages.stale && editRetry?.work === basis.id
                            ? editRetry.revision
                            : basis.revision,
                        expected_assignment_revision: basis.assignment_revision,
                      },
                    });
                  } else {
                    void execute({
                      kind: "delegate",
                      draftKey: createKey,
                      body: { ...assignment, operation_id: api.operationID() },
                    });
                  }
                }}
              />
            </div>
          ) : other ? (
            <OthersTaskDetail
              key={other.id}
              instance={instance}
              task={other}
              listed={!!listedOther}
              canStop={
                collaborate &&
                canStop &&
                hasCeiling(user?.permissions, "runs:cancel")
              }
              queryKey={othersKey}
              changed={() => void client.invalidateQueries({ queryKey: key })}
            />
          ) : detailUnavailable ? (
            <>
              <p>{pages.missingHelp}</p>
              <Button
                variant="outline"
                onClick={() => window.history.replaceState(null, "", listHref)}
              >
                {pages.openAssignments}
              </Button>
            </>
          ) : (
            selected &&
            (detail.isPending || searching ? (
              <p role="status">{t.common.loading}</p>
            ) : detail.isLoadingError ? (
              <Button variant="outline" onClick={() => void detail.refetch()}>
                {pages.retry}
              </Button>
            ) : (
              detail.data &&
              (closing ? (
                <AttemptRecovery
                  key={`${detail.data.id}:${detail.data.attempt?.id}`}
                  record={detail.data}
                  name={instance.name}
                  operations={lifecycleOperations}
                  disabled={
                    busy ||
                    lifecyclePending ||
                    (pending !== null &&
                      (pending.kind !== "activate" ||
                        pending.work !== selected ||
                        pending.body.operation_id !==
                          detail.data.attempt?.activation_id))
                  }
                  submit={(body) =>
                    void execute({
                      kind: "command",
                      work: selected,
                      body,
                    })
                  }
                />
              ) : showingHistory ? (
                <>
                  <p className="text-muted-foreground text-sm wrap-anywhere">
                    {assignmentTitle(detail.data.objective)}
                  </p>
                  <AssignmentHistory
                    instance={instance}
                    work={selected}
                    reader={reader}
                    queryKey={key}
                  />
                </>
              ) : (
                <div>
                  <WorkDetail
                    linkSynth={!!attention}
                    task={task}
                    copy={
                      taskForm &&
                      !attention &&
                      collaborate &&
                      instance.status === "active"
                        ? (record) => create(undefined, record)
                        : undefined
                    }
                    repeats={repeats && !withdrawn}
                    withdrawn={withdrawn}
                    stale={detail.isRefetchError}
                    key={`${selected}:${formVersion}`}
                    recovery={
                      <RecoveryLink
                        record={detail.data}
                        name={instance.name}
                        manager={manage}
                        owner={holder.owner}
                        href={detailHref}
                      />
                    }
                    startFailure={
                      refusedStart?.combined ? refusedStart.refusal : undefined
                    }
                    actionError={error}
                    record={detail.data}
                    row={records.rows.find((r) => r.id === selected)}
                    instance={instance}
                    lifecyclePending={lifecyclePending}
                    unavailable={unavailable}
                    capacity={capacity}
                    changed={() =>
                      void client.invalidateQueries({ queryKey: key })
                    }
                    edit={() => {
                      if (task) {
                        task.edit();
                        return;
                      }
                      window.history.pushState(
                        { assignmentParent: detailHref },
                        "",
                        attention
                          ? detailHref + "&assignment=edit"
                          : synthURL(instance.id, {
                              tab: "work",
                              work: selected,
                              assignment: "edit",
                            }),
                      );
                    }}
                    history={() => {
                      window.history.pushState(
                        { assignmentParent: detailHref },
                        "",
                        attention
                          ? detailHref + "&assignment=history"
                          : synthURL(instance.id, {
                              tab: "work",
                              work: selected,
                              assignment: "history",
                            }),
                      );
                    }}
                    reader={reader}
                    holder={holder}
                    manager={manage}
                    collaborate={collaborate}
                    disabled={disabled}
                    canStop={canStop}
                    canActivate={collaborate && canActivate}
                    activate={(record, recover = false, combined = false) =>
                      execute({
                        kind: "activate",
                        combined,
                        work: record.id,
                        body:
                          recover && record.attempt?.activation_request
                            ? record.attempt.activation_request
                            : {
                                operation_id: api.operationID(),
                                expected_revision: record.revision,
                                expected_assignment_revision:
                                  record.assignment_revision,
                              },
                      })
                    }
                    suggest={(statement) => {
                      if (task) {
                        task.suggest(statement, selected);
                        return;
                      }
                      setFormVersion((value) => value + 1);
                      create(statement);
                    }}
                    queryKey={key}
                    submit={(body) =>
                      void execute({ kind: "command", work: selected, body })
                    }
                  />
                </div>
              ))
            ))
          )}
          {!pageKey && (
            <p
              className={cn(
                "text-muted-foreground max-lg:hidden",
                narrow && "hidden",
              )}
            >
              {(taskForm ? lists : pages).choose}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}

function RecoveryLink({
  record,
  name,
  manager,
  owner,
  href,
}: {
  record: api.WorkRecord;
  name: string;
  manager: boolean;
  owner: string | null;
  href: string;
}) {
  const { t, locale } = useI18n();
  const [aged, setAged] = useState(false);
  useEffect(() => {
    setAged(false);
    const start = Date.parse(record.updated_at);
    if (!Number.isFinite(start)) return;
    const timer = setTimeout(
      () => setAged(true),
      Math.max(0, 120_000 - (Date.now() - start)),
    );
    return () => clearTimeout(timer);
  }, [record.updated_at]);

  if (record.attempt?.status !== "uncertain" || !aged) return null;
  if (!manager)
    return (
      <p>
        {owner === null
          ? t.agentWork.unresolvedAskOwnerless(name)
          : t.agentWork.unresolvedAsk(owner)}
      </p>
    );
  return (
    <Button
      variant="outline"
      onClick={() =>
        window.history.pushState(
          { assignmentParent: href },
          "",
          href + "&assignment=close",
        )
      }
    >
      {assignmentPagesTranslations(locale).closeManually}
    </Button>
  );
}
function AttemptRecovery({
  record,
  name,
  operations,
  disabled,
  submit,
}: {
  record: api.WorkRecord;
  name: string;
  operations: api.LifecycleOperation[];
  disabled: boolean;
  submit: (body: api.WorkCommand) => void;
}) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const [basis, setBasis] = useState(record);
  const [note, setNote] = useState("");
  const receipts = operations
    .filter(
      (item) =>
        item.complete &&
        !item.abandoned &&
        record.attempt?.instance_generation !== undefined &&
        item.generation >= record.attempt.instance_generation,
    )
    .sort((a, b) => b.generation - a.generation);

  const receipt = receipts[0];
  return (
    <form
      className="space-y-2 leading-snug wrap-anywhere"
      onSubmit={(event) => {
        event.preventDefault();
        if (
          disabled ||
          !receipt ||
          !note.trim() ||
          basis.revision !== record.revision ||
          !basis.attempt
        )
          return;
        submit({
          operation_id: api.operationID(),
          action: "reconcile_attempt",
          expected_revision: basis.revision,
          expected_assignment_revision: basis.assignment_revision,
          attempt_id: basis.attempt.id,
          containment_operation_id: receipt.operation_id,
          note: note.trim(),
        });
      }}
    >
      <p className="text-muted-foreground text-sm">
        {assignmentTitle(record.objective)}
      </p>
      <p>{pages.recoveryHelp(name)}</p>
      <ol className="list-decimal space-y-2 pl-6">
        <li>
          <strong>{pages.recoveryStep(name)}</strong>
          {!receipt && (
            <p className="text-muted-foreground text-sm">
              {pages.recoveryPending}
            </p>
          )}
          <Link
            data-theme-part="plain"
            className="control-target inline-flex items-center rounded-lg border px-3"
            href={synthURL(record.instance_id, { tab: "settings" })}
          >
            {pages.settings}
          </Link>
        </li>
        <li>
          <label>
            {pages.describe}
            <textarea
              data-theme-part="field"
              className="mt-1 block min-h-16 w-full rounded-lg border p-2"
              rows={2}
              maxLength={4096}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={disabled}
            />
          </label>
          <p className="text-muted-foreground text-sm">{pages.describeHelp}</p>
          {basis.revision !== record.revision && (
            <Button
              type="button"
              onClick={() => {
                setBasis(record);
                setNote("");
              }}
            >
              {t.agentWork.resetResponse}
            </Button>
          )}
          <Button
            className="mt-3"
            disabled={
              disabled ||
              !receipt ||
              !note.trim() ||
              basis.revision !== record.revision
            }
            aria-busy={disabled}
          >
            {pages.closeWork}
          </Button>
        </li>
      </ol>
    </form>
  );
}

export function AssignmentForm({
  record,
  homeId,
  policy,
  manager,
  disabled,
  submit,
  cancel,
  suggested = "",
  suggestedCriteria = "",
  suggestedDue = null,
}: {
  record?: api.WorkRecord;
  homeId: string | null;
  policy?: WorkPolicy | null;
  manager: boolean;
  disabled: boolean;
  submit: (assignment: api.WorkAssignment) => void;
  cancel?: () => void;
  suggested?: string;
  suggestedCriteria?: string;
  suggestedDue?: string | null;
}) {
  const { t } = useI18n();
  const copy = t.agentWork;
  const [objective, setObjective] = useState(record?.objective ?? suggested);
  const [criteria, setCriteria] = useState(
    record?.success_criteria ?? suggestedCriteria,
  );
  const [responsibility, setResponsibility] = useState(
    record?.responsibility ?? "",
  );
  const [priority, setPriority] = useState<api.WorkPriority>(
    record?.priority ?? policy?.default_priority ?? "normal",
  );
  const [review, setReview] = useState(
    record?.review_required ?? policy?.review_required ?? true,
  );
  const localDate = (value: string) => {
    const date = new Date(value);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
      .toISOString()
      .slice(0, 16);
  };
  const [due, setDue] = useState(
    record?.due_at
      ? localDate(record.due_at)
      : suggestedDue
        ? localDate(suggestedDue)
        : "",
  );
  const [sources, setSources] = useState<api.WorkSource[]>(
    record?.sources
      .filter((source) => source.kind === "space_file")
      .map(({ kind, space_id, path }) => ({ kind, space_id, path })) ?? [],
  );
  const hasUnavailable = !!record?.sources.some(
    (source) => source.kind === "unavailable",
  );
  const [replaceUnavailable, setReplaceUnavailable] = useState(false);
  const [sourcesChanged, setSourcesChanged] = useState(false);
  const [chosen, setChosen] = useState<api.WorkSource | null>(null);
  return (
    <form
      data-theme-part="card"
      className="flex flex-col gap-3 rounded border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (
          disabled ||
          (sourcesChanged && hasUnavailable && !replaceUnavailable)
        )
          return;
        submit({
          objective: objective.trim(),
          success_criteria: criteria.trim(),
          responsibility: responsibility || null,
          ...(manager
            ? {
                priority,
                due_at: due ? new Date(due).toISOString() : null,
                review_required: review,
              }
            : {}),
          ...(!record || sourcesChanged ? { sources } : {}),
        });
      }}
    >
      <fieldset disabled={disabled} className="flex flex-col gap-3">
        <label>
          {copy.objective}
          <Input
            required
            maxLength={4096}
            value={objective}
            onChange={(event) => setObjective(event.target.value)}
          />
        </label>
        <label>
          {copy.criteria}
          <textarea
            data-theme-part="field"
            className="w-full rounded border p-2"
            required
            maxLength={4096}
            value={criteria}
            onChange={(event) => setCriteria(event.target.value)}
          />
        </label>
        {!!policy?.responsibilities?.length && (
          <label>
            {copy.responsibility}
            <select
              data-theme-part="field"
              value={responsibility}
              onChange={(event) => setResponsibility(event.target.value)}
            >
              <option value="">—</option>
              {policy.responsibilities.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {manager && (
          <>
            <label>
              {copy.priority}
              <select
                data-theme-part="field"
                value={priority}
                onChange={(event) =>
                  setPriority(event.target.value as api.WorkPriority)
                }
              >
                {(["low", "normal", "high", "urgent"] as const).map((value) => (
                  <option key={value} value={value}>
                    {copy[value]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {copy.due}
              <Input
                type="datetime-local"
                value={due}
                onChange={(event) => setDue(event.target.value)}
              />
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={review}
                disabled={policy?.review_required !== false}
                onChange={(event) => setReview(event.target.checked)}
              />
              {copy.reviewRequired}
            </label>
          </>
        )}
        <details>
          <summary>{copy.sources}</summary>
          <p className="text-sm">{copy.unchecked}</p>
          {record?.sources.some((source) => source.kind === "unavailable") && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={replaceUnavailable}
                onChange={(event) =>
                  setReplaceUnavailable(event.target.checked)
                }
              />
              {copy.replaceUnavailable}
            </label>
          )}
          <ul>
            {sources.map((source, index) => (
              <li key={`${source.space_id}:${source.path}:${index}`}>
                {source.path}
                <Button
                  type="button"
                  variant="ghost"
                  disabled={hasUnavailable && !replaceUnavailable}
                  onClick={() => {
                    setSources(sources.filter((_, i) => i !== index));
                    setSourcesChanged(true);
                  }}
                >
                  {copy.removeSource}
                </Button>
              </li>
            ))}
          </ul>
          <SourceField
            key={sources.length}
            homeId={homeId}
            labels={copy}
            onChange={setChosen}
          />
          <Button
            type="button"
            variant="outline"
            disabled={
              !chosen ||
              sources.length >= 16 ||
              (hasUnavailable && !replaceUnavailable)
            }
            onClick={() => {
              if (!chosen) return;
              setSources([...sources, chosen]);
              setSourcesChanged(true);
              setChosen(null);
            }}
          >
            {copy.addSource}
          </Button>
        </details>
        <div className="flex gap-2">
          <Button
            type="submit"
            disabled={
              !objective.trim() ||
              !criteria.trim() ||
              (sourcesChanged && hasUnavailable && !replaceUnavailable)
            }
          >
            {record ? copy.save : copy.delegate}
          </Button>
          {cancel && (
            <Button type="button" variant="outline" onClick={cancel}>
              {copy.cancelEdit}
            </Button>
          )}
        </div>
      </fieldset>
    </form>
  );
}

function WorkDetail({
  linkSynth,
  task,
  copy: makeCopy,
  repeats,
  withdrawn,
  startFailure,
  recovery,
  actionError,
  record: liveRecord,
  stale,
  row,
  instance,
  lifecyclePending,
  unavailable,
  capacity,
  changed,
  edit,
  history,
  reader,
  holder,
  manager,
  collaborate,
  disabled,
  queryKey,
  submit,
  canStop,
  canActivate,
  activate,
  suggest,
}: {
  linkSynth: boolean;
  task?: AroundWork;
  copy?: (record: api.WorkRecord) => void;
  /** The newest piece of a task that comes again. */
  repeats: boolean;
  /** Its task was withdrawn, so nothing is changed any more. */
  withdrawn: boolean;
  startFailure?: Refusal;
  row?: api.WorkRecord;
  recovery: React.ReactNode;
  actionError: string | null;
  record: api.WorkRecord;
  /** It could not be read again. */
  stale: boolean;
  instance: SynthDetail;
  lifecyclePending: boolean;
  unavailable?: AgentBlock | null;
  capacity?: api.WorkCapacity;
  changed: () => void;
  edit: () => void;
  history: () => void;
  reader: RefusalReader;
  /** Whoever has the task in hand, as `reader` names the synth's owner. */
  holder: RefusalReader;
  manager: boolean;
  collaborate: boolean;
  disabled: boolean;
  queryKey: unknown[];
  submit: (body: api.WorkCommand) => void;
  canStop: boolean;
  canActivate: boolean;
  activate: (
    record: api.WorkRecord,
    recover?: boolean,
    combined?: boolean,
  ) => Promise<void>;
  suggest: (statement: string) => void;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const pages = assignmentPagesTranslations(locale);
  const labels = assignmentResponses(locale);
  // A newer piece must not take away what is being typed; the server refuses it.
  const [changeable, setChangeable] = useState(repeats);
  if (repeats && !changeable) setChangeable(true);
  // Polling may already see a committed command whose acknowledgement was lost.
  // Keep its exact form available until the caller can confirm the receipt.
  const [held, hold] = useState<{
    record: api.WorkRecord;
    request: InputRequest | undefined;
  }>();
  const record = held?.record ?? liveRecord;
  const opens = openness(liveRecord, locale, stale);
  const recent = useQuery({
    queryKey: [...queryKey, "recent-events", record.id, record.revision],
    queryFn: ({ signal }) => api.workHistory(instance.id, record.id, 0, signal),
    retry: false,
    // Nothing of a task is kept for somebody who left its page or may not read it any more.
    gcTime: 0,
    refetchInterval: (query) => (query.state.status === "error" ? 3000 : false),
  });
  const events = recent.data?.events ?? [];
  const cancelled = events.find((event) => event.action === "cancel");
  const completed = events.find(
    (event) =>
      event.action === "attempt_settled" &&
      event.record.review_state === "reported",
  );
  const progress = events.find(
    (event) =>
      event.action === "progress" && event.record.progress === record.progress,
  );
  const last = events[0];
  const question = useAssignmentQuestion(
    queryKey,
    record.human_input_request_id,
  );
  // The previous question can close before the assignment poll names its replacement.
  // Keep its form mounted, but never submit against a superseded question.
  const [pendingQuestion, setPendingQuestion] = useState<InputRequest>();
  const incoming = question.data;
  const waitingForReplacement =
    !!record.human_input_request_id &&
    !!pendingQuestion &&
    incoming !== null &&
    (incoming?.state === "closed" || !incoming || question.isPlaceholderData);
  const request =
    incoming === null
      ? undefined
      : held
        ? held.request
        : waitingForReplacement
          ? pendingQuestion
          : incoming;
  useLayoutEffect(() => {
    if (!held && !waitingForReplacement)
      setPendingQuestion(request?.state === "pending" ? request : undefined);
  }, [held, waitingForReplacement, request]);
  const responses = useQuery({
    queryKey: [
      ...queryKey,
      "assignment-responses",
      request?.id,
      request?.revision,
    ],
    queryFn: ({ signal }) => questionResponses(request!.id, signal),
    enabled: !!request,
    placeholderData: (previous) =>
      question.isPlaceholderData ? previous : undefined,
    retry: false,
    gcTime: 0,
  });
  const answer = responses.data?.at(-1);
  const legacy =
    !record.human_input_request_id && record.status === "blocked"
      ? record.blocker
      : null;
  // Whoever has it in hand, and with an open task everyone who can use the synth.
  // Only the synth's owner can also answer an older question, one without a request.
  const answers =
    manager ||
    (collaborate &&
      record.mine !== undefined &&
      ((!!legacy && isOwner(instance)) ||
        (request?.purpose === "information" && request.can_answer) ||
        (request?.purpose === "decision" && request.can_decide)));
  const submission = useSubmission(
    record,
    request,
    queryKey,
    reader,
    (current) => activate(current, false, true),
    (locked) => hold(locked ? { record, request } : undefined),
    record.mine === undefined ? reader.isOwner : answers,
  );
  const turning = useTurning(
    record.task
      ? { task: record.task.id }
      : { instance: instance.id, work: record.id },
    liveRecord,
    stale,
  );
  const askedEveryone = useRef(false);
  const asked = useRef<HTMLParagraphElement>(null);
  const isOpen = !!liveRecord.open_to_everyone;
  useLayoutEffect(() => {
    // The button that asked everyone is gone, so what came of it has the focus.
    if (!isOpen || !askedEveryone.current) return;
    askedEveryone.current = false;
    asked.current?.focus();
  }, [isOpen]);
  const askButton = useRef<HTMLButtonElement>(null);
  const notAsked = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    // Until it was read again it stood there as asked, and that had the focus.
    if (turning.failed && document.activeElement === document.body)
      (askButton.current ?? notAsked.current)?.focus();
  }, [turning.failed, isOpen]);
  const draftKey = JSON.stringify([
    "assignment-answer",
    user?.id,
    instance.id,
    record.id,
  ]);
  const answeredLegacy = !!legacy && submission.legacyAnswered === legacy.id;
  useEffect(() => {
    if (
      (reader.isOwner || record.mine !== undefined) &&
      (!record.human_input_request_id
        ? !legacy || answeredLegacy
        : request &&
          (request.purpose !== "information" || request.state !== "pending"))
    )
      writeDraft(draftKey);
  }, [
    reader.isOwner,
    record.mine,
    record.human_input_request_id,
    request,
    legacy,
    draftKey,
    answeredLegacy,
  ]);
  const collaborators = usePersonNames(
    [
      record.creator_id,
      record.giver_id ?? "",
      record.review?.actor_id ?? "",
      cancelled?.actor_id ?? "",
      record.blocker?.resolution?.actor_id ?? "",
      last?.actor_id ?? "",
      submission.faster?.by ?? "",
      submission.waitsFor ?? "",
      ...(responses.data ?? []).map((r) => r.actor_id),
    ],
    true,
  );
  const reports =
    record.review_state === "pending" ||
    record.review_state === "accepted" ||
    record.review_state === "reported";
  const day = new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
  });
  function command(
    action: api.WorkCommand["action"],
    extra: Partial<api.WorkCommand> = {},
    basis = record,
  ) {
    submit({
      operation_id: api.operationID(),
      expected_revision: basis.revision,
      expected_assignment_revision: basis.assignment_revision,
      action,

      ...extra,
    });
  }
  const editable = record.status === "open" || record.status === "blocked";
  const active = unresolved(record);
  function actionButton(action: "cancel" | "reopen" | "reconcile_mandate") {
    return (
      <AssignmentAction
        name={instance.name}
        action={action}
        record={record}
        disabled={disabled}
        error={actionError}
        submit={(basis, text) =>
          command(action, { note: text || undefined }, basis)
        }
      />
    );
  }
  const person = (id: string) => collaborators.get(id) ?? "…";
  const dateOf = (event: api.WorkEvent) => {
    const at = new Date(event.created_at);
    return at.toDateString() === new Date().toDateString()
      ? pages.today
      : day.format(at);
  };
  const restart = record.attempt ? copy.resume : copy.activate;
  const cannot =
    answer?.disposition === "cannot_provide" && request?.state === "pending";
  function statusLine() {
    if (!editable || active) return null;
    if (reader.owner === null) return pages.ownerless(instance.name);
    if (submission.missedStart && !startFailure)
      return labels.notStarted(instance.name);
    if (startFailure && submission.combined) {
      if (submission.combined === "answer") return labels.saved(instance.name);
      if (submission.combined === "decide" && last?.note)
        return labels.decided(last.note.split("\n\n")[0]!, instance.name);
      if (last?.note) return labels.requested(last.note, instance.name);
    }
    if (answeredLegacy) return pages.answered(instance.name);
    if (cannot && holder.isOwner) return pages.cantAnswer(instance.name);
    if (request?.state === "answered") {
      if (answer && answer.disposition !== "cannot_provide")
        return answer.actor_id === user?.id
          ? pages.answered(instance.name)
          : pages.answeredBy(person(answer.actor_id), instance.name);
      if (submission.answeredHere) return pages.answered(instance.name);
      return pages.notRunning(instance.name);
    }
    if (record.human_input_request_id) return null;
    if (submission.changeNote)
      return pages.changes(submission.changeNote, instance.name);
    // A resolution stays on the assignment across later attempts. The list
    // omits last_action after activation, whereas detail never supplies it.
    const recentAction = events.find(
      (e) =>
        e.action === "decide" ||
        e.action === "activate" ||
        e.action === "attempt_settled",
    );
    const matchingList =
      row?.revision === record.revision &&
      row.attempt?.id === record.attempt?.id &&
      row.attempt?.did_not_start !== undefined;
    const resumed = recentAction
      ? recentAction.action !== "decide"
      : matchingList
        ? row.last_action !== "decide"
        : record.attempt &&
          (record.attempt.status !== "succeeded" || !!record.attempt.candidate);
    const resolution = resumed ? undefined : record.blocker?.resolution;
    const decision =
      resolution ??
      (last?.action === "decide" && last.note
        ? { actor_id: last.actor_id, statement: last.note }
        : null);
    if (decision) {
      const text = decision.statement.split("\n\n")[0]!;
      if (decision.actor_id === user?.id)
        return pages.decided(text, instance.name);
      return reader.isOwner || record.mine !== undefined
        ? pages.decidedBy(person(decision.actor_id), text, instance.name)
        : pages.notRunning(instance.name);
    }
    if (last?.action === "reopen")
      return pages.reopened(
        person(last.actor_id),
        dateOf(last),
        instance.name,
        restart,
      );
    if (last?.action === "edit" && events[1]?.record.blocker)
      return pages.edited(person(last.actor_id), dateOf(last), instance.name);
    if (last?.action === "changes_requested" && last.note)
      return pages.changes(last.note, instance.name);
    return null;
  }
  // The run retains its report even after review. Check the snapshot taken
  // when this exact run ended, before any later review or edit.
  const attempt = record.attempt;
  const settlement = attempt?.candidate
    ? events.find(
        (event) =>
          event.action === "attempt_settled" &&
          event.report?.attempt_id === attempt.id,
      )
    : last;
  const uncertainEnding =
    attempt?.status === "succeeded" &&
    !attempt.contained &&
    !record.outcome &&
    ((!!record.blocker && !record.blocker.resolution) ||
      settlement?.action !== "attempt_settled" ||
      settlement.report?.attempt_id !== attempt.id ||
      !!settlement.record.outcome ||
      (!!settlement.record.blocker && !settlement.record.blocker.resolution));
  const line = statusLine();
  const taskCopy = taskPageTranslations(locale);
  const { waitsFor } = submission;
  const resumedBy =
    waitsFor === undefined
      ? null
      : waitsFor === null
        ? taskCopy.open.nobodyResumes
        : taskCopy.onlyOwner(person(waitsFor));
  // On a task's page its set times can be resumed, too.
  const left =
    manager &&
    (record.mine === "account-off" || record.mine === "account-deleted")
      ? record.mine === "account-off"
        ? taskCopy.left.accountOff(
            collaborators.get(record.giver_id ?? record.creator_id, "bare") ??
              "…",
          )
        : taskCopy.left.deleted
      : null;
  const asking = legacy
    ? !answeredLegacy
    : !!record.human_input_request_id &&
      (!request || request.state === "pending");
  const resumeName = task && taskCopy.resumeWork;
  const resumes = canActivate && (record.mine === undefined || manager);
  const canContinue =
    resumes &&
    reader.owner !== null &&
    (!record.human_input_request_id || request?.state === "answered");
  const ready = !record.human_input_request_id || request?.state === "pending";
  const retryRead = responses.isError
    ? () => void responses.refetch()
    : undefined;
  const reported = record.review_state === "reported" && !active;
  const showForm = answers && ready && !answeredLegacy;
  // One answer is enough, so somebody else may have been faster.
  const faster = submission.faster
    ? submission.faster.by
    : record.mine === undefined
      ? undefined
      : request?.state === "answered"
        ? answer?.actor_id
        : last?.action === "decide"
          ? last.actor_id
          : undefined;
  const controls = (
    <>
      {retryRead && !showForm && (
        <div className="space-y-1">
          <p role="alert">{pages.questionsLoadFailed}</p>
          <Button variant="outline" onClick={retryRead}>
            {pages.retry}
          </Button>
        </div>
      )}
      {responses.data?.map((r) => (
        <div key={r.id} className="space-y-1 border-t pt-2">
          <p className="text-muted-foreground text-sm">
            {r.actor_id === user?.id
              ? labels.answered(assignmentTime(r.created_at, locale))
              : labels.by(
                  person(r.actor_id),
                  assignmentTime(r.created_at, locale),
                )}
          </p>
          {r.disposition === "cannot_provide" && (
            <p className="font-semibold">{labels.cant}</p>
          )}
          {r.choice && <p>{r.choice}</p>}
          {r.text && <p className="whitespace-pre-wrap">{r.text}</p>}
          <Sources instance={instance} reader={reader} sources={r.sources} />
        </div>
      ))}
      {showForm && (
        <AssignmentResponseForm
          key={request?.purpose ?? legacy?.kind ?? "review"}
          request={request}
          responses={responses.data ?? []}
          submission={submission}
          retryRead={retryRead}
          refreshing={
            waitingForReplacement ||
            question.isPlaceholderData ||
            (!!request && !responses.data)
          }
          draftKey={draftKey}
          holds={manager}
          withdrawn={withdrawn}
          askEveryone={
            manager &&
            liveRecord.open_to_everyone === false &&
            request &&
            request.purpose !== "review" && (
              <AskEveryone
                button={askButton}
                synth={instance}
                sending={turning.sent !== undefined}
                disabled={disabled || !!submission.sending}
                ask={() => {
                  askedEveryone.current = true;
                  void turning.turn(true).then((done) => {
                    if (!done) askedEveryone.current = false;
                  });
                }}
              />
            )
          }
          resultOf={
            reported
              ? dayText(
                  completed?.created_at ?? record.updated_at,
                  locale,
                  true,
                )
              : undefined
          }
          activation={{
            instance,
            record,
            reader,
            allowed: canActivate,
            disabled,
            pending: lifecyclePending,
            capacity,
            unavailable,
            activate: () => void activate(record),
          }}
        />
      )}
    </>
  );
  // Beside its other parts, or beside those of the task it was done for.
  const FilesHeading = task ? "h3" : "h2";
  const besides = (
    <>
      <section aria-label={t.agentInstances.tabs.files} className="space-y-2">
        <FilesHeading className="font-medium">
          {t.agentInstances.tabs.files}
        </FilesHeading>
        <AreaFiles
          key={record.id}
          synth={instance}
          area={{ kind: "assignment", instance: instance.id, work: record.id }}
          reader={reader}
          empty={t.storageSpaces.empty}
        />
      </section>
      <div className="bg-card divide-y rounded-xl border [&>a]:px-4 [&>button]:h-auto [&>button]:w-full [&>button]:rounded-none [&>button]:px-4 [&>button]:py-3 [&>button]:text-left [&>button]:whitespace-normal">
        {record.attempt?.conversation_readable && record.attempt.thread_id && (
          <Link
            className="control-target flex flex-col justify-center py-3"
            href={pathOfThread({ thread_id: record.attempt.thread_id })}
          >
            <span>
              {task
                ? taskPageTranslations(locale).itsConversation
                : pages.conversation}
            </span>
            <span className="text-muted-foreground text-sm">
              {pages.readOnly}
            </span>
          </Link>
        )}
        <Button variant="ghost" onClick={history} className="justify-start">
          {copy.history}
        </Button>
        {makeCopy && (
          <Button
            variant="ghost"
            className="justify-start"
            onClick={() => makeCopy(record)}
          >
            {scheduledTaskOverviewTranslations(locale).makeCopy}
          </Button>
        )}
        {!task && manager && editable && (!active || canStop) && (
          <Button
            variant="ghost"
            className="justify-start"
            disabled={disabled}
            onClick={edit}
          >
            {pages.actionEdit}
          </Button>
        )}
        {!task &&
          manager &&
          (!active || canStop) &&
          (editable || record.status === "submitted") &&
          actionButton("cancel")}
        {manager &&
          !task?.withdrawn &&
          !active &&
          (record.status === "completed" || record.status === "cancelled") &&
          actionButton("reopen")}
      </div>
    </>
  );
  return (
    <article className="flex min-w-0 flex-col gap-4 wrap-anywhere">
      {!task && (
        <p className="text-muted-foreground text-sm">
          {linkSynth ? (
            <Link
              className="control-target text-primary inline-flex items-center underline"
              href={synthURL(instance.id)}
            >
              {instance.name}
            </Link>
          ) : (
            instance.name
          )}{" "}
          · {opens && `${opens} · `}
          {pages.given(
            collaborators.get(record.creator_id) ?? "…",
            day.format(new Date(record.created_at)),
          )}
          {record.due_at &&
            ` · ${pages.dueBy(day.format(new Date(record.due_at)))}`}
        </p>
      )}
      {question.isError && request && (
        <AssignmentRefresh retry={() => void question.refetch()} />
      )}
      {submission.stale && (
        <p role="alert" tabIndex={-1} data-stale-assignment>
          {faster === null
            ? taskCopy.open.fasterUnknown
            : faster && faster !== user?.id
              ? taskCopy.open.faster(person(faster))
              : submission.stale}
        </p>
      )}
      <div
        className="empty:-mt-4"
        tabIndex={-1}
        data-assignment-status
        data-told-next
        aria-live="polite"
      >
        {!task?.withdrawn && record.status === "cancelled" && cancelled && (
          <p className="bg-accent flex gap-2 rounded-xl p-4">
            <Info aria-hidden className="text-primary size-5 shrink-0" />
            {pages.withdrawn(
              collaborators.get(cancelled?.actor_id ?? "") ?? "…",
              day.format(new Date(cancelled.created_at)),
            )}
          </p>
        )}
        {record.review && (
          <p className="flex gap-2 rounded-xl bg-emerald-500/10 p-4">
            <Check
              className="size-5 shrink-0 text-emerald-700 dark:text-emerald-300"
              aria-hidden
            />
            {pages.accepted(
              collaborators.get(record.review.actor_id) ?? "…",
              day.format(new Date(record.review.accepted_at)),
            )}
          </p>
        )}
        {!task?.repeats && record.review_state === "reported" && completed && (
          <p className="flex gap-2 rounded-xl bg-emerald-500/10 p-4">
            <Check
              className="size-5 shrink-0 text-emerald-700 dark:text-emerald-300"
              aria-hidden
            />
            {pages.reported(
              instance.name,
              day.format(new Date(completed.created_at)),
            )}
          </p>
        )}
        {left &&
          editable &&
          !active &&
          !asking &&
          !(reports && record.review_state === "pending") && <p>{left}</p>}
        {editable &&
        !active &&
        reader.owner !== null &&
        record.needs_mandate_reconciliation &&
        instance.status === "active" ? (
          <section className="flex gap-2 rounded-xl bg-amber-500/10 p-4">
            <TriangleAlert
              aria-hidden
              className="mt-1 size-5 shrink-0 text-amber-800 dark:text-amber-300"
            />
            <div className="min-w-0 flex-1 space-y-3">
              <p>
                {holder.isOwner
                  ? pages.confirmBlock(instance.name)
                  : holder.owner === null
                    ? copy.reconcileNeededOwnerless(instance.name)
                    : copy.reconcileNeeded(
                        instance.name,
                        holder.ownerSubject ?? holder.owner,
                      )}
              </p>
              {manager && actionButton("reconcile_mandate")}
            </div>
          </section>
        ) : (
          (editable || active) &&
          (line && instance.status === "active" ? (
            <div
              className={`relative space-y-3 rounded-xl p-4 pl-11 ${reader.owner === null || startFailure || submission.missedStart ? "bg-amber-500/10" : cannot ? "bg-accent" : "bg-emerald-500/10"}`}
            >
              {reader.owner === null ||
              startFailure ||
              submission.missedStart ? (
                <TriangleAlert
                  aria-hidden
                  className="absolute top-4 left-4 size-5 text-amber-800 dark:text-amber-300"
                />
              ) : cannot ? (
                <Info
                  aria-hidden
                  className="text-primary absolute top-4 left-4 size-5"
                />
              ) : (
                <Check
                  aria-hidden
                  className="absolute top-4 left-4 size-5 text-emerald-700 dark:text-emerald-300"
                />
              )}
              <p className={startFailure ? "font-semibold" : undefined}>
                {line}
                {resumedBy && (locale === "zh-CN" ? "" : " ") + resumedBy}
              </p>
              {startFailure?.reason &&
                !activationBlock({
                  pending: lifecyclePending,
                  instance,
                  record,
                  capacity,
                  unavailable,
                }) && (
                  <WorkActivationRefusal
                    instance={instance}
                    reader={reader}
                    onlyKnown
                    refusal={startFailure}
                    action={copy.resume}
                    capacity={capacity}
                  />
                )}
              {cannot && manager && (
                <Button
                  variant="outline"
                  className="w-full"
                  onClick={edit}
                  disabled={disabled}
                >
                  {pages.editAssignment}
                </Button>
              )}
              <WorkActivation
                instance={instance}
                reader={reader}
                record={record}
                allowed={canContinue}
                disabled={disabled}
                pending={lifecyclePending}
                unavailable={unavailable}
                capacity={capacity}
                activate={() => activate(record)}
                statusAction={
                  last?.action === "reopen" && !record.attempt
                    ? "activate"
                    : "resume"
                }
                resumeName={resumeName}
                reasonFirst={!!startFailure}
              />
            </div>
          ) : !active && !!record.human_input_request_id ? null : (
            <WorkAttemptBox
              recovery={recovery}
              uncertainEnding={uncertainEnding}
              ofTask={task?.ended}
              readAnswer={request?.state === "answered"}
              instance={instance}
              reader={reader}
              holder={holder}
              record={
                record.attempt &&
                row?.attempt?.id === record.attempt.id &&
                row.attempt.did_not_start
                  ? {
                      ...record,
                      attempt: { ...record.attempt, did_not_start: true },
                    }
                  : record
              }
              manager={manager}
              collaborate={collaborate}
              canStop={canStop}
              canResume={resumes && editable && !active}
              disabled={disabled}
              queryKey={queryKey}
              changed={changed}
              activation={
                <WorkActivation
                  instance={instance}
                  record={record}
                  allowed={canContinue}
                  resumeName={resumeName}
                  reader={reader}
                  pending={lifecyclePending}
                  unavailable={unavailable}
                  capacity={capacity}
                  disabled={disabled}
                  activate={() => activate(record)}
                />
              }
            />
          ))
        )}
      </div>
      {(!!legacy || !!record.human_input_request_id) &&
        request?.purpose !== "review" &&
        request?.state !== "closed" && (
          <>
            <AssignmentQuestion
              instance={instance}
              reader={reader}
              query={question}
              request={request}
              legacy={legacy}
              answers={
                record.mine === undefined ? reader.isOwner : answers && ready
              }
              only={
                record.mine === undefined && !reader.isOwner
                  ? reader.owner
                  : null
              }
            >
              {isOpen &&
                !(turning.failed && stale) &&
                request?.state === "pending" && (
                  <p
                    ref={asked}
                    tabIndex={-1}
                    className="text-muted-foreground"
                  >
                    {holder.isOwner
                      ? taskPageTranslations(locale).open.asked(instance.name)
                      : taskPageTranslations(locale).open.askedFor(
                          instance.name,
                          person(record.giver_id ?? record.creator_id),
                        )}
                  </p>
                )}
              {legacy && record.mine !== undefined && !answers && (
                <p className="text-muted-foreground">
                  {holder.owner === null
                    ? pages.waitingForOwner
                    : pages.waitingFor(holder.owner)}
                </p>
              )}
              {left && asking && (
                <p className="text-muted-foreground">{left}</p>
              )}
              {controls}
              {turning.failed && (!isOpen || stale) && (
                <p
                  ref={notAsked}
                  role="alert"
                  tabIndex={-1}
                  className="text-destructive text-sm"
                >
                  {t.agentInstances.operationError}
                </p>
              )}
            </AssignmentQuestion>
            {liveRecord.open_to_everyone === undefined &&
              instance.sharing === "shared" && (
                <p className="text-muted-foreground text-sm">
                  {labels.share(instance.name)}
                </p>
              )}
          </>
        )}
      {reports && record.outcome && (
        <section
          data-theme-part="card"
          className="border-input bg-card space-y-2 rounded-xl border p-3"
        >
          <div className="text-muted-foreground flex flex-wrap justify-between gap-x-3 text-sm">
            <h2 className="font-semibold">{pages.reports(instance.name)}</h2>
            {task && completed && (
              <time dateTime={completed.created_at}>
                {dayText(completed.created_at, locale)}
              </time>
            )}
          </div>
          <p className="whitespace-pre-wrap">{record.outcome.statement}</p>
          <Sources
            sources={record.outcome.sources}
            instance={instance}
            reader={reader}
          />
          {record.review_state === "pending" && !holder.isOwner && (
            <p className="text-muted-foreground">
              {holder.owner === null
                ? pages.ownerless(instance.name)
                : pages.waitsReview(holder.owner)}
            </p>
          )}
          {left && record.review_state === "pending" && (
            <p className="text-muted-foreground">{left}</p>
          )}
          {(record.review_state === "pending" ||
            (reported && changeable && manager)) &&
            controls}
        </section>
      )}
      {!task && (
        <section
          data-theme-part="card"
          className="border-border bg-card space-y-4 rounded-xl border p-4 [&_h3]:text-sm"
        >
          <h2 className="font-semibold">{pages.brief}</h2>
          {assignmentTitle(record.objective) !== record.objective.trim() && (
            <div>
              <h3 className="font-medium">{pages.whatToDo}</h3>
              <p className="whitespace-pre-wrap">{record.objective}</p>
            </div>
          )}
          {record.success_criteria && (
            <div>
              <h3 className="font-medium">{pages.doneWhen}</h3>
              <p className="whitespace-pre-wrap">{record.success_criteria}</p>
            </div>
          )}
          {record.sources.length > 0 && (
            <div className="space-y-2">
              <h3 className="font-medium">{pages.filesToUse}</h3>
              <Sources
                sources={record.sources}
                instance={instance}
                reader={reader}
              />
            </div>
          )}
          {!!record.responsibility && (
            <div>
              <h3 className="font-medium">{copy.responsibility}</h3>
              <p>{record.responsibility}</p>
            </div>
          )}
          <div>
            <h3 className="font-medium">{copy.priority}</h3>
            <p>{copy[record.priority ?? "normal"]}</p>
          </div>
          {record.review_required &&
            (holder.isOwner || holder.owner !== null) && (
              <div>
                <h3 className="font-medium">{pages.reviewLabel}</h3>
                <p>
                  {holder.isOwner
                    ? pages.review
                    : pages.ownerReviews(holder.owner!)}
                </p>
              </div>
            )}
          {/* What was made at a set time goes with its task, which has the switch. */}
          {!record.task && (
            <TaskSwitch
              target={{ instance: instance.id, work: record.id }}
              synth={instance}
              task={liveRecord}
              stale={stale}
            />
          )}
        </section>
      )}
      {record.progress &&
        record.status !== "completed" &&
        record.status !== "cancelled" && (
          <section className="space-y-1">
            <h2 className="font-semibold">{copy.progress}</h2>
            {record.progress && (
              <p className="whitespace-pre-wrap">{record.progress}</p>
            )}
            {progress && (
              <time
                className="text-muted-foreground"
                dateTime={progress.created_at}
              >
                {assignmentTime(progress.created_at, locale)}
              </time>
            )}
          </section>
        )}
      {canActivate &&
        active &&
        record.attempt?.requester_id === user?.id &&
        record.attempt?.status === "starting" &&
        !record.attempt?.run_id &&
        record.attempt?.activation_request && (
          <div>
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => activate(record, true)}
            >
              {copy.recoverActivation}
            </Button>
            <p>{copy.recoverActivationNote}</p>
          </div>
        )}
      {record.suggestion && (
        <section>
          <h2 className="font-semibold">{pages.suggests(instance.name)}</h2>
          <p className="whitespace-pre-wrap">{record.suggestion.statement}</p>
          {collaborate && (
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => suggest(record.suggestion!.statement)}
            >
              {pages.fromSuggestion}
            </Button>
          )}
        </section>
      )}
      {record.outcome && !reports && (
        <>
          <p className="whitespace-pre-wrap">{record.outcome.statement}</p>
          <Sources
            standalone
            sources={record.outcome.sources}
            instance={instance}
            reader={reader}
          />
        </>
      )}
      <AssignmentQuestionsHistory
        decisions={events}
        revision={record.revision}
        instance={instance}
        reader={reader}
        work={record.id}
        queryKey={queryKey}
      />
      {task?.besides === undefined
        ? besides
        : task.besides && createPortal(besides, task.besides)}
    </article>
  );
}
