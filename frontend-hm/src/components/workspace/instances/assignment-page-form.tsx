"use client";

import { TriangleAlert } from "lucide-react";
import { useCallback, useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
import type {
  VisibleWorkSource,
  WorkAssignment,
  WorkPriority,
  WorkRecord,
} from "@/core/agent-instances/api";
import type { SynthDetail } from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

import { AssignmentFilePicker } from "./assignment-file-picker";
import { NARROW_BUTTON } from "./narrow-button";

function localDate(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isFinite(date.valueOf())
    ? new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
        .toISOString()
        .slice(0, 16)
    : "";
}

const pathsOf = (sources: VisibleWorkSource[]) =>
  JSON.stringify(
    sources.map((source) =>
      source.kind === "space_file" ? [source.space_id, source.path] : null,
    ),
  );

type DraftText = { objective: string; criteria: string };
export function restoredText(key: string | undefined) {
  if (!key) return;
  try {
    const saved = JSON.parse(
      sessionStorage.getItem(key) ?? "null",
    ) as Partial<DraftText> | null;
    if (
      typeof saved?.objective === "string" &&
      typeof saved.criteria === "string"
    )
      return { objective: saved.objective, criteria: saved.criteria };
  } catch {
    /* Browser storage can be unavailable. */
  }
}
export function storeAssignmentText(
  key: string | undefined,
  draft?: DraftText,
) {
  if (!key) return;
  try {
    if (!draft || (!draft.objective && !draft.criteria))
      sessionStorage.removeItem(key);
    else
      sessionStorage.setItem(
        key,
        JSON.stringify({
          objective: draft.objective,
          criteria: draft.criteria,
        }),
      );
  } catch {
    /* The current form still works without browser storage. */
  }
}
export function AssignmentPageForm({
  draftKey,
  resuming,
  instance,
  policy,
  manager,
  record,
  suggested = "",
  suggestedFrom,
  saving,
  retry,
  error,
  submit,
  cancelHref,
  leave,
}: {
  draftKey?: string;
  resuming?: WorkAssignment;
  instance: SynthDetail;
  policy?: WorkPolicy | null;
  manager: boolean;
  record?: WorkRecord;
  suggested?: string;
  /** The assignment on which the synth suggested those words. */
  suggestedFrom?: string;
  saving: boolean;
  retry?: () => void;
  error?: string | null;
  submit: (assignment: WorkAssignment, basis?: WorkRecord) => void;
  cancelHref: string;
  leave: (href: string) => void;
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const work = t.agentWork;
  const id = useId();
  const [basis] = useState(record);
  // The assignment whose suggestion filled the form, which may change after.
  const [from] = useState(suggestedFrom);
  const [initial] = useState(() => ({
    objective: basis?.objective ?? suggested,
    criteria: basis?.success_criteria ?? "",
    responsibility: basis?.responsibility ?? resuming?.responsibility ?? "",
    priority:
      basis?.priority ??
      resuming?.priority ??
      policy?.default_priority ??
      "normal",
    review:
      basis?.review_required ??
      resuming?.review_required ??
      policy?.review_required ??
      true,
    due: localDate(basis?.due_at ?? resuming?.due_at),
  }));
  const [restored] = useState(() =>
    resuming
      ? { objective: resuming.objective, criteria: resuming.success_criteria }
      : restoredText(draftKey),
  );
  const [draft, setDraft] = useState(() => ({ ...initial, ...restored }));
  const [sources, setSources] = useState<VisibleWorkSource[]>(
    basis?.sources ?? resuming?.sources ?? [],
  );
  const [replaceMissing, setReplaceMissing] = useState(false);
  const needsConsent =
    basis?.sources.some((source) => source.kind === "unavailable") &&
    !replaceMissing;
  const [submitted, setSubmitted] = useState(false);
  const [leaving, setLeaving] = useState<string | null>(null);
  const objective = useRef<HTMLTextAreaElement>(null);
  const criteria = useRef<HTMLTextAreaElement>(null);
  const refusal = useRef<HTMLDivElement>(null);
  const endSaid = useRef<HTMLParagraphElement>(null);
  const opener = useRef<HTMLElement>(null);
  const keepEditing = useRef<HTMLButtonElement>(null);
  const sourcesChanged =
    sources !== (basis?.sources ?? resuming?.sources ?? sources);
  const invalidObjective = submitted && !draft.objective.trim();
  const invalidCriteria = submitted && !draft.criteria.trim();
  const unavailable =
    sourcesChanged && sources.some((source) => source.kind === "unavailable");
  // It ended meanwhile. While an answer is awaited or missing, that is told first.
  const end =
    basis &&
    !saving &&
    !retry &&
    (record?.status === "cancelled" || record?.status === "completed")
      ? record.status
      : null;
  // Also after an answer that was lost, what was typed can be stored.
  const stored =
    !!end &&
    !!record &&
    draft.objective.trim() === record.objective &&
    draft.criteria.trim() === record.success_criteria &&
    draft.responsibility === (record.responsibility ?? "") &&
    (!manager ||
      (draft.priority === record.priority &&
        draft.review === record.review_required &&
        draft.due === localDate(record.due_at))) &&
    (!sourcesChanged || pathsOf(sources) === pathsOf(record.sources));
  const ended = end && copy[stored ? "ended" : "editEnded"][end];
  const dirty =
    !stored &&
    (retry !== undefined ||
      (basis ? sourcesChanged : sources.length > 0) ||
      (Object.keys(initial) as Array<keyof typeof initial>).some(
        (field) => draft[field] !== initial[field],
      ));
  const guard = useWorkspaceNavigationGuard();
  const interceptLeave = useCallback(
    (href: string, trigger: HTMLElement) => {
      if (saving) return true;
      if (!dirty) return false;
      opener.current = trigger;
      setLeaving(href);
      return true;
    },
    [dirty, saving],
  );

  useLayoutEffect(() => {
    if (!guard) return;
    guard.current = interceptLeave;
    return () => {
      if (guard.current === interceptLeave) guard.current = null;
    };
  }, [guard, interceptLeave]);

  const openQuestion =
    !!record?.human_input_request_id ||
    (!!record?.blocker && !record.blocker.resolution);
  const warnAtSave = openQuestion && error === copy.stale;
  const refused = !saving && !ended && (!!error || !!retry);
  useLayoutEffect(() => {
    if (refused) refusal.current?.focus({ preventScroll: true });
  }, [refused]);
  useLayoutEffect(() => {
    if (refused && document.activeElement === refusal.current) {
      refusal.current?.scrollIntoView?.({
        block: warnAtSave ? "center" : "nearest",
      });
    }
  }, [refused, warnAtSave]);
  useLayoutEffect(() => {
    if (!ended) return;
    // Whatever had the focus is gone or switched off. Somebody who is typing
    // stays there, and sees beside the field why nothing more goes in.
    const at = document.activeElement;
    if (at === document.body || at?.matches(":disabled"))
      endSaid.current?.focus({ preventScroll: true });
    endSaid.current?.scrollIntoView?.({ block: "nearest" });
  }, [ended]);

  function edit<K extends keyof typeof initial>(
    field: K,
    value: (typeof initial)[K],
  ) {
    const next = { ...draft, [field]: value };
    if (field === "objective" || field === "criteria")
      storeAssignmentText(draftKey, next);
    setDraft(next);
  }

  function save() {
    if (saving || retry || ended) return;
    setSubmitted(true);
    if (!draft.objective.trim() || !draft.criteria.trim()) {
      const firstInvalid = draft.objective.trim() ? criteria : objective;
      firstInvalid.current?.focus();
      return;
    }
    if (unavailable) return;
    const editableSources = sources.flatMap((source) =>
      source.kind === "space_file"
        ? [{ kind: source.kind, space_id: source.space_id, path: source.path }]
        : [],
    );
    submit(
      {
        objective: draft.objective.trim(),
        success_criteria: draft.criteria.trim(),
        responsibility: draft.responsibility || null,
        ...(manager
          ? {
              priority: draft.priority,
              due_at: draft.due ? new Date(draft.due).toISOString() : null,
              review_required: draft.review,
            }
          : {}),
        ...(!basis || sourcesChanged ? { sources: editableSources } : {}),
        // The server keeps the age of a suggestion that is sent as it stands.
        ...(!basis && from
          ? {
              words_from: {
                work_id: from,
                suggestion: true as const,
                unaltered:
                  draft.objective.trim() === initial.objective.trim()
                    ? ["words" as const]
                    : [],
              },
            }
          : {}),
      },
      basis,
    );
  }

  return (
    <>
      <form
        noValidate
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        {restored && <p role="status">{copy.restoredText}</p>}
        {record?.attempt &&
          ["starting", "running"].includes(record.attempt.status) && (
            <p className="flex gap-2 rounded-xl bg-amber-500/10 p-4 wrap-anywhere">
              <TriangleAlert className="size-5 shrink-0" aria-hidden />
              {copy.editWorking(instance.name)}
            </p>
          )}
        {openQuestion && !warnAtSave && !ended && (
          <p className="flex gap-2 rounded-xl bg-amber-500/10 p-4 wrap-anywhere">
            <TriangleAlert className="size-5 shrink-0" aria-hidden />
            {copy.editQuestion}
          </p>
        )}
        <div className="min-w-0 space-y-4">
          <fieldset disabled={saving || !!retry} className="min-w-0 space-y-4">
            <label className="block space-y-1 font-medium">
              <span id={`${id}-objective-label`}>{copy.objective}</span>
              <textarea
                data-theme-part="field"
                ref={objective}
                readOnly={!!ended}
                maxLength={4096}
                value={draft.objective}
                onChange={(event) => edit("objective", event.target.value)}
                placeholder={copy.objectiveExample}
                aria-labelledby={`${id}-objective-label`}
                aria-required="true"
                aria-invalid={invalidObjective}
                aria-describedby={
                  invalidObjective ? `${id}-objective` : undefined
                }
                className="border-input bg-card focus-visible:outline-ring aria-invalid:border-destructive min-h-32 w-full rounded-lg border px-3 py-2 font-normal focus-visible:outline-2"
              />
              {invalidObjective && (
                <span
                  id={`${id}-objective`}
                  className="text-destructive block text-sm"
                >
                  {copy.objectiveRequired}
                </span>
              )}
            </label>
            {ended && (
              <p
                ref={endSaid}
                tabIndex={-1}
                role="alert"
                className="text-destructive scroll-my-4 wrap-anywhere"
              >
                {ended}
              </p>
            )}
            <label className="block space-y-1 font-medium">
              <span id={`${id}-criteria-label`}>{copy.criteria}</span>
              <textarea
                data-theme-part="field"
                ref={criteria}
                readOnly={!!ended}
                maxLength={4096}
                value={draft.criteria}
                onChange={(event) => edit("criteria", event.target.value)}
                aria-labelledby={`${id}-criteria-label`}
                aria-required="true"
                aria-invalid={invalidCriteria}
                aria-describedby={`${id}-criteria`}
                className="border-input bg-card focus-visible:outline-ring aria-invalid:border-destructive min-h-24 w-full rounded-lg border px-3 py-2 font-normal focus-visible:outline-2"
              />
              <span
                id={`${id}-criteria`}
                className={
                  invalidCriteria
                    ? "text-destructive block text-sm"
                    : "text-muted-foreground block text-sm"
                }
              >
                {invalidCriteria ? copy.criteriaRequired : copy.criteriaHelp}
              </span>
            </label>
          </fieldset>
          <fieldset
            disabled={saving || !!retry || !!ended}
            className="min-w-0 space-y-4"
          >
            {!!policy?.responsibilities?.length && (
              <label className="block space-y-1">
                {work.responsibility}
                <select
                  data-theme-part="field"
                  className="control-target border-input bg-card block w-full rounded-lg border px-3"
                  value={draft.responsibility}
                  onChange={(event) =>
                    edit("responsibility", event.target.value)
                  }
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
            <section className="space-y-2">
              <h2 className="font-medium">{copy.files}</h2>
              {basis?.sources.some(
                (source) => source.kind === "unavailable",
              ) && (
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={replaceMissing}
                    disabled={replaceMissing}
                    onChange={() => {
                      setReplaceMissing(true);
                      setSources((current) =>
                        current.filter(
                          (source) => source.kind !== "unavailable",
                        ),
                      );
                    }}
                  />
                  {work.replaceUnavailable}
                </label>
              )}
              {sources.length > 0 && (
                <ul className="space-y-2">
                  {sources.map((source, index) => {
                    const name =
                      source.kind === "space_file"
                        ? (source.path.split("/").at(-1) ?? "")
                        : work.unavailableSource;
                    return (
                      <li
                        data-theme-part="card"
                        key={
                          source.kind === "space_file"
                            ? `${source.space_id}:${source.path}`
                            : `unavailable-${index}`
                        }
                        className="border-border bg-card flex items-center justify-between gap-2 rounded-lg border p-2"
                      >
                        <span className="min-w-0 wrap-anywhere">{name}</span>
                        <Button
                          type="button"
                          variant="outline"
                          disabled={needsConsent}
                          aria-label={copy.removeFile(name)}
                          onClick={() =>
                            setSources((current) =>
                              current.filter((_, item) => item !== index),
                            )
                          }
                        >
                          {work.removeSource}
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              )}
              {unavailable && (
                <p role="alert" className="text-destructive text-sm">
                  {work.replaceUnavailable}
                </p>
              )}
              <AssignmentFilePicker
                instance={instance}
                selected={sources.filter(
                  (source) => source.kind === "space_file",
                )}
                add={(source) => setSources((current) => [...current, source])}
              />
              <p className="text-muted-foreground text-sm">{copy.filesHelp}</p>
            </section>
            {manager && (
              <>
                <label className="block space-y-1 font-medium">
                  {copy.dueField}
                  <Input
                    type="datetime-local"
                    value={draft.due}
                    onChange={(event) => edit("due", event.target.value)}
                    aria-describedby={`${id}-due`}
                  />
                  <span
                    id={`${id}-due`}
                    className="text-muted-foreground block text-sm font-normal"
                  >
                    {copy.dueHelp}
                  </span>
                </label>
                <label className="block space-y-1 font-medium">
                  {work.priority}
                  <select
                    data-theme-part="field"
                    className="control-target border-input bg-card block w-full rounded-lg border px-3"
                    value={draft.priority}
                    onChange={(event) =>
                      edit("priority", event.target.value as WorkPriority)
                    }
                  >
                    {(["low", "normal", "high", "urgent"] as const).map(
                      (priority) => (
                        <option key={priority} value={priority}>
                          {work[priority]}
                        </option>
                      ),
                    )}
                  </select>
                </label>
                {policy?.review_required === false ? (
                  <label className="control-target flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={draft.review}
                      onChange={(event) => edit("review", event.target.checked)}
                    />
                    {work.reviewRequired}
                  </label>
                ) : (
                  <p>{copy.review}</p>
                )}
              </>
            )}
          </fieldset>
        </div>
        {instance.sharing === "shared" && (
          <p className="text-muted-foreground text-sm wrap-anywhere">
            {work.sharedNotice(instance.name)}
          </p>
        )}
        {!basis && (
          <p className="text-muted-foreground text-sm">{copy.saveHelp}</p>
        )}
        {(!!error || retry !== undefined) && !ended && (
          <div
            ref={refusal}
            tabIndex={-1}
            role="alert"
            className="text-destructive wrap-anywhere"
          >
            {retry ? copy.unconfirmed : error}
            {warnAtSave && (
              <p className="mt-2 font-medium">{copy.editQuestion}</p>
            )}
          </div>
        )}
        <div className="@container">
          <div className="flex flex-wrap gap-2">
            {retry ? (
              <Button
                type="button"
                className={NARROW_BUTTON}
                disabled={saving}
                aria-busy={saving}
                onClick={retry}
              >
                {saving ? t.common.loading : copy.retry}
              </Button>
            ) : ended ? null : (
              <Button
                type="submit"
                className={NARROW_BUTTON}
                disabled={saving}
                aria-busy={saving}
              >
                {saving
                  ? t.common.loading
                  : basis
                    ? copy.saveChanges
                    : copy.save}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              onClick={(event) => {
                if (!interceptLeave(cancelHref, event.currentTarget))
                  leave(cancelHref);
              }}
            >
              {t.common.cancel}
            </Button>
          </div>
        </div>
      </form>
      <Dialog
        open={leaving !== null}
        onOpenChange={(open) => {
          if (!open) setLeaving(null);
        }}
      >
        <DialogContent
          returnFocus={opener}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            keepEditing.current?.focus({ preventScroll: true });
          }}
        >
          <DialogTitle>{copy.leaveTitle}</DialogTitle>
          <DialogDescription>{copy.leaveHelp}</DialogDescription>
          <DialogFooter>
            <Button
              ref={keepEditing}
              type="button"
              variant="outline"
              onClick={() => setLeaving(null)}
            >
              {copy.keepEditing}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                if (leaving) {
                  storeAssignmentText(draftKey);
                  closeWorkspaceDialogThen(
                    () => setLeaving(null),
                    () => leave(leaving),
                  );
                }
              }}
            >
              {copy.leave}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
