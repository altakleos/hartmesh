"use client";

import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ActorName } from "@/components/workspace/actor-name";
import { usePersonName } from "@/components/workspace/person-name";
import {
  synthURL,
  type AssignmentView,
} from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { readRefusal, type Refusal } from "@/core/agent-instances/errors";
import type { AgentBlock } from "@/core/agent-instances/presentation";
import {
  synthRefusal,
  type RefusalReader,
} from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { assignmentTitle } from "@/core/agent-instances/work-presentation";
import type { WorkPolicy } from "@/core/agents/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { AreaFiles } from "./area-files";
import { AssignmentList } from "./assignment-list";
import { AssignmentPageForm } from "./assignment-page-form";
import { useRefusalReader } from "./refusal-reader";
import { SourceField } from "./source-field";
import { WorkActivation, WorkActivationRefusal } from "./work-activation";
import { WorkAttemptBox, WorkContainedNotice } from "./work-attempt-box";
import { WorkSources as Sources } from "./work-sources";

interface Props {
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
  lifecycleOperations?: api.LifecycleOperation[];
}
type Pending =
  | { kind: "delegate"; body: api.WorkAssignment & { operation_id: string } }
  | { kind: "command"; work: string; body: api.WorkCommand }
  | { kind: "activate"; work: string; body: api.WorkActivation };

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
  instance,
  policy,
  canRead,
  canWrite,
  lifecyclePending,
  canActivate = false,
  canStop = false,
  initialWork,
  view,
  lifecycleOperations = [],
  unavailable,
}: Props) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const pages = assignmentPagesTranslations(locale);
  const baseReader = useRefusalReader(instance);
  const ownerSubject = usePersonName(instance.owner_id ?? "", "sentence");
  const reader = { ...baseReader, ownerSubject: ownerSubject ?? undefined };
  const branding = useBranding();
  const client = useQueryClient();
  const router = useRouter();
  const account = useFileActionLifetime();
  const captureSignal = useSpaceActionSignal();
  const inspect = canRead;
  const manage = inspect && canWrite && isOwner(instance);
  const collaborate = inspect && canWrite;
  const [finishedCount, setFinishedCount] = useState(5);
  const loadingOlder = useRef(false);
  const narrow = useIsMobile(1024);
  const container = useRef<HTMLElement>(null);
  const detailPane = useRef<HTMLDivElement>(null);
  const listPosition = useRef<{ id?: string; top: number } | null>(null);
  const focusedView = useRef<string | null>(null);
  const creating = view === "new";
  const [newFormParent, setNewFormParent] = useState<string | null>(null);
  const editing = view === "edit" && manage;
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
    const href = synthURL(instance.id, { tab: "work", work });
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

  function create() {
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
    setPending(null);
    setError(null);
    setSuggested("");
  }
  const [suggested, setSuggested] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [activationFailure, setActivationFailure] = useState<{
    work: string;
    refusal: Refusal;
    action: string;
  } | null>(null);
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
  const records = useInfiniteQuery({
    queryKey: [...key, "list"],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      api.listWork(instance.id, pageParam, signal),
    getNextPageParam: (page, _pages, offset) =>
      page.work.length === 50 ? offset + 50 : undefined,
    enabled: inspect,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 5000,
  });
  const detail = useQuery({
    queryKey: [...key, "record", selected],
    queryFn: ({ signal }) => api.getWork(instance.id, selected!, signal),
    enabled: inspect && !!selected,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 3000,
  });
  const editingRecord = editing ? detail.data : undefined;
  const form = creating || !!editingRecord;
  const detailHref = selected
    ? synthURL(instance.id, { tab: "work", work: selected })
    : listHref;
  const pageKey = creating
    ? "new"
    : editingRecord
      ? `edit:${selected}`
      : (selected ?? (initialWork ? "missing" : null));
  const detailUnavailable =
    pageKey === "missing" ||
    (detail.error instanceof api.InstanceApiError &&
      [403, 404].includes(detail.error.status));
  const DetailHeading = narrow ? "h1" : "h2";
  const detailTitle = detailUnavailable
    ? pages.missing
    : detail.error
      ? pages.detailLoadFailed
      : detail.data
        ? assignmentTitle(detail.data.objective)
        : pages.assignment;
  useLayoutEffect(() => {
    const scroll = container.current?.closest<HTMLElement>(
      "[data-synth-detail-scroll]",
    );
    if (!pageKey) {
      focusedView.current = null;
      if (!listPosition.current || records.isPending) return;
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
      listPosition.current = null;
      return;
    }
    if (focusedView.current === pageKey) return;
    const heading = detailPane.current?.querySelector<HTMLElement>(
      "[data-assignment-heading]",
    );
    if (!heading) return;
    if (scroll && (narrow || form)) scroll.scrollTop = 0;
    heading.focus({ preventScroll: true });
    focusedView.current = pageKey;
  }, [
    form,
    detail.data?.id,
    detail.isError,
    narrow,
    pageKey,
    records.isPending,
  ]);
  useEffect(() => {
    if (
      activationFailure &&
      detail.data?.id === activationFailure.work &&
      unresolved(detail.data)
    )
      setActivationFailure(null);
  }, [activationFailure, detail.data]);
  async function execute(intent: Pending) {
    if (busyRef.current || !account.active) return;
    busyRef.current = true;
    const signal = captureSignal();
    setBusy(true);
    setPending(intent);
    setError(null);
    setActivationFailure(null);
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
      setPending(null);
      const edited = intent.kind === "command" && intent.body.action === "edit";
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
        select(result.id);
      }
      setSuggested("");
      setFormVersion((value) => value + 1);
      await client.invalidateQueries({ queryKey: key });
    } catch (failure) {
      if (signal.aborted || !account.active) return;
      // A definite rejection permits correcting the draft. Unknown transport
      // outcomes retain the exact body/ID; never silently duplicate delegation.
      const definite =
        failure instanceof api.InstanceApiError &&
        failure.status >= 400 &&
        failure.status < 500;
      let observed: api.WorkRecord | null = null;
      if (definite) {
        let unreserved = intent.kind !== "activate";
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
        if (unreserved) setPending(null);
      }
      if (
        definite &&
        intent.kind === "activate" &&
        observed &&
        unresolved(observed)
      ) {
        setPending(null);
      } else if (definite && intent.kind === "activate" && observed) {
        setActivationFailure({
          work: intent.work,
          refusal: readRefusal(failure) ?? { extra: {} },
          action: observed.attempt ? copy.resume : copy.activate,
        });
      } else
        setError(
          definite && intent.kind !== "activate"
            ? (synthRefusal(t, failure.reason, reader, {
                file:
                  typeof failure.extra.path === "string"
                    ? (failure.extra.path.split("/").at(-1) ?? "")
                    : "",
              }) ?? t.agentInstances.operationError)
            : copy.unconfirmed,
        );
      if (definite) await client.invalidateQueries({ queryKey: key });
    } finally {
      busyRef.current = false;
      if (!signal.aborted && account.active) setBusy(false);
    }
  }
  const disabled = busy || pending !== null;
  const capacity = records.isError
    ? undefined
    : records.data?.pages[0]?.work_capacity;
  let creationRefusal: string | null = null;
  if (
    unavailable?.reason === "operator-hold" ||
    instance.execution?.reason === "operator-hold"
  ) {
    creationRefusal = `${branding.providerLabel ? pages.heldBy(branding.providerLabel) : pages.held} ${pages.heldAnswers(instance.name)}`;
  } else if (instance.status !== "active") {
    creationRefusal = reader.isOwner
      ? pages.pausedOwner(instance.name)
      : pages.pausedReader(instance.name, reader.owner ?? t.people.unknown);
  } else if (lifecyclePending) {
    creationRefusal = t.agentInstances.pending(instance.name);
  }
  async function showOlder(hidden: number) {
    if (loadingOlder.current) return;
    const increment = finishedCount < 25 ? 5 : 20;
    if (hidden) {
      setFinishedCount((count) => count + Math.min(hidden, increment));
      return;
    }
    loadingOlder.current = true;
    try {
      const result = await records.fetchNextPage();
      if (!result.isError) setFinishedCount((count) => count + increment);
    } finally {
      loadingOlder.current = false;
    }
  }
  if (!inspect) return null;
  return (
    <section
      ref={container}
      className="flex flex-col gap-3"
      aria-label={copy.title}
    >
      {error && !form && <p role="alert">{error}</p>}
      {selected === activationFailure?.work &&
        !detail.isError &&
        detail.data &&
        !unresolved(detail.data) && (
          <WorkActivationRefusal
            instance={instance}
            reader={reader}
            refusal={activationFailure.refusal}
            action={activationFailure.action}
            capacity={capacity}
          />
        )}
      {pending && !form && (
        <Button disabled={busy} onClick={() => void execute(pending)}>
          {copy.retry}
        </Button>
      )}
      <div
        className={cn(
          "grid min-w-0 gap-6",
          !form && "lg:grid-cols-[minmax(0,340px)_minmax(0,1fr)]",
        )}
      >
        <div className={cn(form && "hidden", pageKey && "max-lg:hidden")}>
          <AssignmentList
            reader={reader}
            records={records.data?.pages.flatMap((page) => page.work) ?? []}
            loading={records.isPending}
            failed={records.isError && !records.data}
            retry={() => void records.refetch()}
            canCreate={collaborate}
            creationRefusal={creationRefusal}
            create={create}
            selected={selected}
            select={select}
            finishedCount={finishedCount}
            hasNextPage={records.hasNextPage}
            loadingOlder={records.isFetchingNextPage}
            showOlder={(hidden) => void showOlder(hidden)}
          />
        </div>
        <div ref={detailPane} className="min-w-0 space-y-3">
          {!form && saved?.id === selected && (
            <p role="status">{saved.message}</p>
          )}
          {!!pageKey && !form && (
            <DetailHeading
              data-assignment-heading
              tabIndex={-1}
              className="text-xl font-semibold wrap-anywhere"
            >
              {detailTitle}
            </DetailHeading>
          )}
          {form ? (
            <div className="space-y-4">
              <h1
                data-assignment-heading
                tabIndex={-1}
                className="text-xl font-semibold"
              >
                {editingRecord ? pages.editAssignment : pages.newAssignment}
              </h1>
              <p className="text-muted-foreground wrap-anywhere">
                {pages.forSynth(instance.name)}
              </p>
              <AssignmentPageForm
                key={editingRecord?.id ?? formVersion}
                instance={instance}
                policy={policy}
                manager={manage}
                record={editingRecord}
                suggested={editingRecord ? undefined : suggested}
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
                        expected_revision: basis.revision,
                        expected_assignment_revision: basis.assignment_revision,
                      },
                    });
                  } else {
                    void execute({
                      kind: "delegate",
                      body: { ...assignment, operation_id: api.operationID() },
                    });
                  }
                }}
              />
            </div>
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
            (detail.isPending ? (
              <p role="status">{t.common.loading}</p>
            ) : detail.error ? (
              <Button variant="outline" onClick={() => void detail.refetch()}>
                {pages.retry}
              </Button>
            ) : (
              detail.data && (
                <div>
                  <WorkDetail
                    key={`${selected}:${formVersion}`}
                    record={detail.data}
                    instance={instance}
                    lifecyclePending={lifecyclePending}
                    unavailable={unavailable}
                    capacity={capacity}
                    changed={() =>
                      void client.invalidateQueries({ queryKey: key })
                    }
                    edit={() => {
                      window.history.pushState(
                        { assignmentParent: detailHref },
                        "",
                        synthURL(instance.id, {
                          tab: "work",
                          work: selected,
                          assignment: "edit",
                        }),
                      );
                    }}
                    reader={reader}
                    manager={manage}
                    collaborate={collaborate}
                    disabled={disabled || records.isError || records.isPending}
                    canStop={canStop}
                    canActivate={collaborate && canActivate}
                    activate={(record, recover = false) =>
                      void execute({
                        kind: "activate",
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
                      setSuggested(statement);
                      setFormVersion((value) => value + 1);
                      create();
                    }}
                    queryKey={key}
                    submit={(body) =>
                      void execute({ kind: "command", work: selected, body })
                    }
                  />
                  {detail.data.attempt &&
                    ["stopping", "uncertain"].includes(
                      detail.data.attempt.status,
                    ) && (
                      <AttemptRecovery
                        key={`${detail.data.id}:${detail.data.attempt.id}`}
                        record={detail.data}
                        name={instance.name}
                        manager={manage}
                        owner={reader.owner}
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
                    )}
                </div>
              )
            ))
          )}
          {!pageKey && (
            <p className="text-muted-foreground max-lg:hidden">
              {pages.choose}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}

function AttemptRecovery({
  record,
  name,
  manager,
  owner,
  operations,
  disabled,
  submit,
}: {
  record: api.WorkRecord;
  name: string;
  manager: boolean;
  /** Null while the synth has no owner. */
  owner: string | null;
  operations: api.LifecycleOperation[];
  disabled: boolean;
  submit: (body: api.WorkCommand) => void;
}) {
  const { t } = useI18n();
  const copy = t.agentWork;
  const [basis, setBasis] = useState(record);
  const [operation, setOperation] = useState("");
  const [note, setNote] = useState("");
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
  const receipts = operations
    .filter(
      (item) =>
        item.complete &&
        !item.abandoned &&
        record.attempt?.instance_generation !== undefined &&
        item.generation >= record.attempt.instance_generation,
    )
    .sort((a, b) => b.generation - a.generation);
  if (!manager)
    return aged ? (
      <p>
        {owner === null
          ? copy.unresolvedAskOwnerless(name)
          : copy.unresolvedAsk(owner)}
      </p>
    ) : null;
  return (
    <details>
      <summary>{copy.advanced}</summary>
      {!receipts.length ? (
        <p>{copy.manualFirst(name)}</p>
      ) : (
        <form
          className="mt-3 space-y-2 rounded border p-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (
              disabled ||
              !operation ||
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
              containment_operation_id: operation,
              note: note.trim(),
            });
          }}
        >
          <h5>{copy.reconcileAttempt}</h5>
          <p>{copy.containmentNotice(name)}</p>
          <label>
            {copy.containmentReceipt(name)}
            <select
              value={operation}
              disabled={disabled}
              onChange={(event) => setOperation(event.target.value)}
            >
              <option value="">—</option>
              {receipts.map((item, index) => (
                <option key={item.operation_id} value={item.operation_id}>
                  {t.agentInstances.lifecycleAction[item.action]}
                  {index === 0 ? ` ${copy.latest}` : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            {copy.note}
            <textarea
              required
              maxLength={4096}
              disabled={disabled}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          {basis.revision !== record.revision && (
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setBasis(record);
                setNote("");
                setOperation("");
              }}
            >
              {copy.resetResponse}
            </Button>
          )}
          <Button
            type="submit"
            disabled={
              disabled ||
              !operation ||
              !note.trim() ||
              basis.revision !== record.revision
            }
          >
            {copy.reconcileAttempt}
          </Button>
        </form>
      )}
    </details>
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
  record,
  instance,
  lifecyclePending,
  unavailable,
  capacity,
  changed,
  edit,
  reader,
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
  record: api.WorkRecord;
  instance: SynthDetail;
  lifecyclePending: boolean;
  unavailable?: AgentBlock | null;
  capacity?: api.WorkCapacity;
  changed: () => void;
  edit: () => void;
  reader: RefusalReader;
  manager: boolean;
  collaborate: boolean;
  disabled: boolean;
  queryKey: unknown[];
  submit: (body: api.WorkCommand) => void;
  canStop: boolean;
  canActivate: boolean;
  activate: (record: api.WorkRecord, recover?: boolean) => void;
  suggest: (statement: string) => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.agentWork;
  const [note, setNote] = useState("");
  const [acceptanceBasis, setAcceptanceBasis] = useState<api.WorkRecord | null>(
    null,
  );
  const [noteBasis, setNoteBasis] = useState<api.WorkRecord | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const history = useQuery({
    queryKey: [...queryKey, "history", record.id, offset],
    queryFn: ({ signal }) =>
      api.workHistory(record.instance_id, record.id, offset, signal),
    enabled: historyOpen,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  function command(
    action: api.WorkCommand["action"],
    extra: Partial<api.WorkCommand> = {},
    basis = noteBasis ?? record,
  ) {
    submit({
      operation_id: api.operationID(),
      expected_revision: basis.revision,
      expected_assignment_revision: basis.assignment_revision,
      action,
      ...(note.trim() ? { note: note.trim() } : {}),
      ...extra,
    });
  }
  const editable = record.status === "open" || record.status === "blocked";
  const active = unresolved(record);
  return (
    <article className="flex flex-col gap-3 rounded border p-4">
      <p>
        {copy[record.status]} · {copy[record.priority ?? "normal"]}
      </p>
      <p className="whitespace-pre-wrap">{record.success_criteria}</p>
      <p>
        {copy.creator}: <ActorName id={record.creator_id} instance={instance} />
      </p>
      <p>
        {copy.lastActivity}: {new Date(record.updated_at).toLocaleString()}
      </p>
      {record.due_at && (
        <p>
          {copy.due}: {new Date(record.due_at).toLocaleString()}
        </p>
      )}
      {record.progress && (
        <p>
          {copy.progress}: {record.progress}
        </p>
      )}
      {record.next_action && (
        <p>
          {copy.nextAction}: {record.next_action}
        </p>
      )}
      <Sources sources={record.sources} instance={instance} reader={reader} />
      <WorkAttemptBox
        instance={instance}
        reader={reader}
        record={record}
        manager={manager}
        collaborate={collaborate}
        canStop={canStop}
        canResume={canActivate && editable && !active}
        disabled={disabled}
        queryKey={queryKey}
        changed={changed}
        activation={
          <WorkActivation
            instance={instance}
            record={record}
            allowed={canActivate}
            reader={reader}
            pending={lifecyclePending}
            unavailable={unavailable}
            capacity={capacity}
            disabled={disabled}
            activate={() => activate(record)}
          />
        }
      />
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
          <h5>{copy.suggestion}</h5>
          <p>{record.suggestion.statement}</p>
          {collaborate && (
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => suggest(record.suggestion!.statement)}
            >
              {copy.delegateSuggestion}
            </Button>
          )}
        </section>
      )}
      {record.outcome && (
        <>
          <p className="whitespace-pre-wrap">{record.outcome.statement}</p>
          <Sources
            sources={record.outcome.sources}
            instance={instance}
            reader={reader}
          />
        </>
      )}
      <section aria-label={t.agentInstances.tabs.files} className="space-y-2">
        <h5 className="font-medium">{t.agentInstances.tabs.files}</h5>
        <AreaFiles
          key={record.id}
          synth={instance}
          area={{ kind: "assignment", instance: instance.id, work: record.id }}
          reader={reader}
          empty={t.storageSpaces.empty}
        />
      </section>
      <p className="text-muted-foreground text-sm">{copy.unchecked}</p>
      {record.review && (
        <p>
          {copy.acceptedBy}:{" "}
          <ActorName id={record.review.actor_id} instance={instance} />
        </p>
      )}
      {record.review_state === "reported" && (
        <p>{copy.reportedComplete(instance.name)}</p>
      )}
      {record.blocker && (
        <p className="whitespace-pre-wrap">{record.blocker.question}</p>
      )}
      {manager && (
        <label>
          {copy.note}
          <textarea
            maxLength={4096}
            className="w-full rounded border p-2"
            disabled={disabled}
            value={note}
            onChange={(event) => {
              setNote(event.target.value);
              if (!event.target.value) setNoteBasis(null);
              else if (!noteBasis) setNoteBasis(record);
            }}
          />
        </label>
      )}
      {noteBasis && noteBasis.revision !== record.revision && (
        <Button
          variant="outline"
          disabled={disabled}
          onClick={() => {
            setNote("");
            setNoteBasis(null);
            setAcceptanceBasis(null);
          }}
        >
          {copy.resetResponse}
        </Button>
      )}
      <div className="flex flex-wrap gap-2">
        {manager && editable && (!active || canStop) && (
          <Button variant="outline" disabled={disabled} onClick={edit}>
            {copy.edit}
          </Button>
        )}
        {manager &&
          editable &&
          !active &&
          record.needs_mandate_reconciliation && (
            <Button
              disabled={disabled || !note.trim()}
              onClick={() => command("reconcile_mandate")}
            >
              {copy.reconcile_mandate}
            </Button>
          )}
        {manager &&
          (!active || canStop) &&
          (editable || record.status === "submitted") && (
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => command("cancel")}
            >
              {copy.cancel}
            </Button>
          )}
        {manager &&
          !active &&
          (record.status === "completed" || record.status === "cancelled") && (
            <Button
              disabled={disabled || !note.trim()}
              onClick={() => command("reopen")}
            >
              {copy.reopen}
            </Button>
          )}
        {manager && record.status === "submitted" && (
          <Button
            disabled={disabled || !note.trim()}
            onClick={() => command("changes_requested")}
          >
            {copy.changes_requested}
          </Button>
        )}
      </div>
      {manager &&
        !record.human_input_request_id &&
        record.status === "submitted" &&
        record.outcome && (
          <>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={acceptanceBasis?.revision === record.revision}
                disabled={disabled}
                onChange={(event) =>
                  setAcceptanceBasis(event.target.checked ? record : null)
                }
              />
              {copy.acceptUnchecked}
            </label>
            <Button
              disabled={
                disabled || acceptanceBasis?.revision !== record.revision
              }
              onClick={() =>
                command(
                  "accept",
                  {
                    outcome_id: record.outcome!.id,
                    evidence_revision: record.outcome!.evidence_revision,
                    basis: "outcome_statement",
                    acknowledge_unchecked_sources: true,
                  },
                  acceptanceBasis ?? record,
                )
              }
            >
              {copy.accept}
            </Button>
          </>
        )}
      {!record.human_input_request_id &&
        record.status === "blocked" &&
        record.blocker && (
          <>
            <p>{copy.inputNotice(instance.name)}</p>
            {manager && (
              <Button
                disabled={disabled || !note.trim()}
                onClick={() =>
                  command("input", {
                    blocker_id: record.blocker!.id,
                    blocker_revision: record.blocker!.revision,
                  })
                }
              >
                {copy.input}
              </Button>
            )}
            {manager && record.blocker.kind === "decision" && (
              <Button
                disabled={disabled || !note.trim()}
                onClick={() =>
                  command("decide", {
                    blocker_id: record.blocker!.id,
                    blocker_revision: record.blocker!.revision,
                  })
                }
              >
                {copy.decide}
              </Button>
            )}
          </>
        )}
      <details onToggle={(event) => setHistoryOpen(event.currentTarget.open)}>
        <summary>{copy.history}</summary>
        {history.isFetching && <p>{t.common.loading}</p>}
        {history.error ? (
          <p role="alert">{t.agentInstances.operationError}</p>
        ) : (
          history.data?.events.map((event) => (
            <div className="my-2 rounded border p-2" key={event.id}>
              <p>
                <ActorName
                  id={event.actor_id}
                  kind={event.actor_kind}
                  instance={instance}
                />{" "}
                · {new Date(event.created_at).toLocaleString()} ·{" "}
                {Object.hasOwn(copy.event, event.action)
                  ? copy.event[event.action as keyof typeof copy.event]
                  : copy.event.other}
              </p>
              <p>
                {event.record.objective} · {copy[event.record.status]}
              </p>
              <p>{event.record.success_criteria}</p>
              {event.note && (
                <p className="whitespace-pre-wrap">{event.note}</p>
              )}
              {event.record.outcome && <p>{event.record.outcome.statement}</p>}
              {event.report?.statement && <p>{event.report.statement}</p>}
              {event.action === "attempt_contained" && (
                <WorkContainedNotice
                  reason={event.report?.reason ?? ""}
                  instance={instance}
                />
              )}
              {event.report?.sources && (
                <Sources
                  sources={event.report.sources}
                  instance={instance}
                  reader={reader}
                />
              )}
              {event.report?.status && (
                <p>
                  {copy.execution(instance.name)}:{" "}
                  {copy.attemptStatus[
                    event.report.status as keyof typeof copy.attemptStatus
                  ] ?? copy.event.other}
                </p>
              )}
              {event.record.review && (
                <p>
                  {copy.acceptedBy}:{" "}
                  <ActorName
                    id={event.record.review.actor_id}
                    instance={instance}
                  />
                </p>
              )}
              <Sources
                sources={event.record.sources}
                instance={instance}
                reader={reader}
              />
            </div>
          ))
        )}
        <Button
          variant="outline"
          disabled={offset === 0}
          onClick={() => setOffset((value) => Math.max(0, value - 50))}
        >
          {copy.previous}
        </Button>
        <Button
          variant="outline"
          disabled={history.data?.events.length !== 50}
          onClick={() => setOffset((value) => value + 50)}
        >
          {copy.next}
        </Button>
      </details>
    </article>
  );
}
