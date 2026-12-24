"use client";

import { XIcon } from "lucide-react";
import { useId, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { AssignmentFilePicker } from "@/components/workspace/instances/assignment-file-picker";
import { TaskPicker } from "@/components/workspace/scheduled-task-picker";
import type { WorkPriority } from "@/core/agent-instances/api";
import { dateTimeText } from "@/core/agent-instances/dates";
import type { SynthView } from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { reviewIsOpen, type TaskDraft } from "@/core/synth-tasks/form";

import { FieldError } from "./field-error";
import { SELECT } from "./task-who";

type Beside = TaskDraft["beside"][string];

/** What a task can do without. */
export function TaskDetailsFields({
  draft,
  doer,
  policy,
  doneError,
  filesError,
  conversationMissing,
  conversationTitle,
  conversationRefusal,
  priority,
  change,
}: {
  draft: TaskDraft;
  doer: SynthView | null;
  policy?: WorkPolicy | null;
  doneError?: string;
  filesError?: string;
  conversationMissing: boolean;
  conversationTitle?: string | null;
  conversationRefusal?: ReactNode;
  /** Work that exists can have one. Nothing is ordered by it, so it is only told. */
  priority?: WorkPriority;
  change: (part: Partial<TaskDraft>) => void;
}) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const copy = taskFormTranslations(locale);
  const id = useId();
  return (
    <>
      <div className="grid min-w-0 gap-1.5">
        <label className="font-semibold" htmlFor={`${id}-done`}>
          {copy.done}
        </label>
        <Textarea
          id={`${id}-done`}
          value={draft.done}
          onChange={(event) => change({ done: event.target.value })}
          aria-invalid={!!doneError}
          aria-describedby={`${doneError ? `${id}-done-error ` : ""}${id}-done-help`}
        />
        <FieldError id={`${id}-done-error`}>{doneError}</FieldError>
        <p id={`${id}-done-help`} className="text-muted-foreground text-sm">
          {pages.criteriaHelp}
        </p>
      </div>
      {doer ? (
        <SynthDetails
          key={doer.id}
          synth={doer}
          policy={policy}
          reviewOpen={reviewIsOpen(draft, doer, policy)}
          filesError={filesError}
          beside={draft.beside[doer.id] ?? {}}
          change={(part) =>
            change({
              beside: {
                ...draft.beside,
                [doer.id]: { ...draft.beside[doer.id], ...part },
              },
            })
          }
        />
      ) : (
        <Destination
          draft={draft}
          missing={conversationMissing}
          title={conversationTitle}
          refusal={conversationRefusal}
          change={change}
        />
      )}
      {draft.due && (
        <Removable label={copy.noDue} remove={() => change({ due: null })}>
          {pages.dueBy(dateTimeText(draft.due, locale))}
        </Removable>
      )}
      {priority && priority !== "normal" && (
        <p>
          {t.agentWork.priority}
          {": "}
          {t.agentWork[priority]}
        </p>
      )}
    </>
  );
}

function SynthDetails({
  synth,
  policy,
  reviewOpen,
  filesError,
  beside,
  change,
}: {
  synth: SynthView;
  policy?: WorkPolicy | null;
  reviewOpen: boolean;
  filesError?: string;
  beside: Beside;
  change: (part: Beside) => void;
}) {
  const { t, locale } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const id = useId();
  const { files = [], copied } = beside;
  const nameOf = (path: string) => path.split("/").at(-1) ?? "";
  const entries = [
    ...(copied?.paths ?? []).map((path) => ({
      key: `conversation:${path}`,
      name: nameOf(path),
      remove: () => {
        const paths = copied!.paths.filter((other) => other !== path);
        change({ copied: paths.length ? { ...copied!, paths } : undefined });
      },
    })),
    ...files.map((file, index) => ({
      key:
        file.kind === "space_file"
          ? `${file.space_id}:${file.path}`
          : // Its place among its kind: it stays when another file goes.
            `unavailable:${files.slice(0, index).filter(({ kind }) => kind === "unavailable").length}`,
      name:
        file.kind === "space_file"
          ? nameOf(file.path)
          : t.agentWork.unavailableSource,
      remove: () => change({ files: files.filter((other) => other !== file) }),
    })),
  ];
  return (
    <>
      <section
        aria-labelledby={`${id}-files`}
        data-invalid={!!filesError || undefined}
        aria-describedby={filesError ? `${id}-files-error` : undefined}
        tabIndex={-1}
        className="grid min-w-0 gap-2 outline-none"
      >
        <h3 id={`${id}-files`} className="font-semibold">
          {pages.files}
        </h3>
        {entries.length > 0 && (
          <ul className="grid gap-2">
            {entries.map(({ key, name, remove }) => (
              <Removable
                key={key}
                as="li"
                label={pages.removeFile(name)}
                remove={remove}
              >
                {name}
              </Removable>
            ))}
          </ul>
        )}
        <FieldError id={`${id}-files-error`}>{filesError}</FieldError>
        <div>
          <AssignmentFilePicker
            instance={synth}
            selected={files.filter((file) => file.kind === "space_file")}
            add={(file) => change({ files: [...files, file] })}
          />
        </div>
        <p className="text-muted-foreground text-sm">{pages.filesHelp}</p>
      </section>
      {!!policy?.responsibilities?.length && (
        <div className="grid min-w-0 gap-1.5">
          <label className="font-semibold" htmlFor={`${id}-duty`}>
            {t.agentWork.responsibility}
          </label>
          <select
            id={`${id}-duty`}
            data-theme-part="field"
            className={SELECT}
            value={beside.responsibility ?? ""}
            onChange={(event) => change({ responsibility: event.target.value })}
          >
            <option value="">—</option>
            {policy.responsibilities.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
      )}
      {reviewOpen && (
        <label className="control-target flex items-center gap-2">
          <input
            type="checkbox"
            checked={beside.review ?? false}
            onChange={(event) => change({ review: event.target.checked })}
          />
          {t.agentWork.reviewRequired}
        </label>
      )}
    </>
  );
}

/** The button goes away with what it removes: the next control here takes the focus, or the one before. */
function focusBeside(button: HTMLElement) {
  const controls = [
    ...(button
      .closest("[data-task-details]")
      ?.querySelectorAll<HTMLElement>(":is(button,input,select,textarea)") ??
      []),
  ];
  const at = controls.indexOf(button);
  (controls[at + 1] ?? controls[at - 1])?.focus();
}

/** Something the task has, with a button that takes it away. */
function Removable({
  as: Tag = "div",
  label,
  remove,
  children,
}: {
  as?: "li" | "div";
  label: string;
  remove: () => void;
  children: ReactNode;
}) {
  return (
    <Tag
      data-theme-part="card"
      className="border-border bg-card flex items-center justify-between gap-2 rounded-lg border py-1 pr-1 pl-3"
    >
      <span className="min-w-0 wrap-anywhere">{children}</span>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="control-target shrink-0"
        aria-label={label}
        onClick={({ currentTarget }) => {
          focusBeside(currentTarget);
          remove();
        }}
      >
        <XIcon aria-hidden />
      </Button>
    </Tag>
  );
}

/** Where the assistant answers. */
function Destination({
  draft: { same, conversation },
  missing,
  title,
  refusal,
  change,
}: {
  draft: TaskDraft;
  missing: boolean;
  title?: string | null;
  refusal?: ReactNode;
  change: (part: Partial<TaskDraft>) => void;
}) {
  const { locale, t } = useI18n();
  const copy = t.scheduledTasks.editor;
  const id = useId();
  const opener = useRef<HTMLButtonElement>(null);
  const [picking, setPicking] = useState(false);
  const [chosen, setChosen] = useState<string>();
  return (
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
            className="mt-1"
            aria-label={reuse ? copy.reuse : copy.fresh}
            aria-describedby={`${id}-${reuse}`}
            checked={same === reuse}
            onChange={() => change({ same: reuse })}
          />
          <span className="min-w-0 wrap-anywhere">
            {reuse ? copy.reuse : copy.fresh}
            <span
              id={`${id}-${reuse}`}
              className="text-muted-foreground block text-sm"
            >
              {reuse
                ? copy.reuseHelp
                : taskFormTranslations(locale).answersAlone}
            </span>
          </span>
        </label>
      ))}
      {same && (
        <>
          <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
            <span className="min-w-0 wrap-anywhere">
              {conversation
                ? (chosen ?? title ?? t.agentInstances.conversations.untitled)
                : copy.none}
            </span>
            <Button
              type="button"
              variant="outline"
              ref={opener}
              aria-invalid={missing}
              aria-describedby={missing ? `${id}-missing` : undefined}
              onClick={() => setPicking(true)}
            >
              {conversation ? copy.change : copy.choose}
            </Button>
          </div>
          <FieldError id={`${id}-missing`}>
            {missing && copy.needChat}
          </FieldError>
          <p className="text-muted-foreground text-sm">{copy.wait}</p>
          {picking && (
            <TaskPicker
              kind="chat"
              returnFocus={opener}
              selected={conversation}
              choose={(next, name) => {
                setChosen(name);
                change({ conversation: next });
              }}
              close={() => setPicking(false)}
            />
          )}
        </>
      )}
      {refusal}
    </fieldset>
  );
}
