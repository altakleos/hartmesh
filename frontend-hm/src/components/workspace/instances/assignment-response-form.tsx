"use client";
import { TriangleAlert } from "lucide-react";
import {
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { operationID, type WorkCommand } from "@/core/agent-instances/api";
import type { InputRequest, InputResponse } from "@/core/attention/api";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";
import { useIsMobile } from "@/hooks/use-mobile";

import { AnswerFiles, useAnswerFiles } from "./answer-files";
import type { Act, Submission, useSubmission } from "./assignment-submission";
import {
  activationBlock,
  WorkActivation,
  type WorkActivationProps,
} from "./work-activation";

function readDraft(key: string): { question: string; text: string } | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null") as {
      question?: unknown;
      text?: unknown;
    } | null;
    if (typeof value?.text === "string" && typeof value.question === "string")
      return { text: value.text, question: value.question };
  } catch {
    /* Storage may be disabled. */
  }
  return null;
}
export function writeDraft(key: string, text = "", question = "") {
  try {
    if (text) sessionStorage.setItem(key, JSON.stringify({ text, question }));
    else sessionStorage.removeItem(key);
  } catch {
    /* Keep the in-memory draft. */
  }
}

/** Where the page says how the task is now. */
const told = () => {
  const box = document.querySelector<HTMLElement>("[data-told-next]");
  return box?.matches("[tabindex]")
    ? box
    : box?.querySelector<HTMLElement>("[tabindex]");
};

export function AssignmentResponseForm({
  activation,
  request,
  responses,
  submission,
  refreshing,
  retryRead,
  draftKey,
  resultOf,
  withdrawn,
  holds,
  askEveryone,
}: {
  /** The reader has the task in hand. Others can only answer, and it goes on. */
  holds: boolean;
  /** Stands beside the ways to answer. */
  askEveryone?: React.ReactNode;
  /** The day of a result nobody has to review: all that can be asked for is a change of this one. */
  resultOf?: string;
  /** The task was withdrawn: a result can still be accepted, and no longer be changed. */
  withdrawn: boolean;
  activation: WorkActivationProps;
  request?: InputRequest;
  responses: InputResponse[];
  submission: ReturnType<typeof useSubmission>;
  refreshing: boolean;
  retryRead?: () => void;
  draftKey: string;
}) {
  const { instance, record } = activation;
  const { locale, t } = useI18n();
  const copy = assignmentResponses(locale);
  const pages = assignmentPagesTranslations(locale);
  const mobile = useIsMobile();
  const Modal = mobile ? Sheet : Dialog,
    Content = mobile ? SheetContent : DialogContent,
    Title = mobile ? SheetTitle : DialogTitle,
    Trigger = mobile ? SheetTrigger : DialogTrigger;
  const purpose =
    request?.purpose ??
    (record.status === "submitted" || resultOf !== undefined
      ? "review"
      : record.blocker?.kind);
  const decision = purpose === "decision",
    review = purpose === "review",
    info = purpose === "information";
  const choices = request?.choices ?? [];
  const identity = request?.id ?? record.blocker?.id ?? "";
  const [draft] = useState(() => (info ? readDraft(draftKey) : null));
  const [text, setText] = useState(draft?.text ?? "");
  const [choice, setChoice] = useState<number | null>(
    decision && !choices.length ? -1 : null,
  );
  const [note, setNote] = useState("");
  const files = useAnswerFiles(activation);
  const [queued, setQueued] = useState<{
    resume: boolean;
    identity: string;
    revision: number;
  } | null>(null);
  const [ack, setAck] = useState<number>();
  const checked = ack === record.revision;
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [invalid, setInvalid] = useState("");
  const [previous, setPrevious] = useState(draft?.question ?? identity);
  const [changed, setChanged] = useState(false);
  const id = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const first = useRef<HTMLInputElement>(null);
  const tick = useRef<HTMLInputElement>(null);
  const why = useRef<HTMLTextAreaElement>(null);
  const noteField = useRef<HTMLTextAreaElement>(null);
  const { sending, retry, failure } = submission;
  const locked = !!queued || !!sending || !!retry || activation.disabled;
  if (previous !== identity) {
    setPrevious(identity);
    if (info && (text || choice !== null || files.attachments.length))
      setChanged(true);
    setChoice(decision && !choices.length ? -1 : null);
  }
  useEffect(() => {
    if (submission.stale) setOpen(false);
  }, [submission.stale]);
  // What is being typed stays to be copied. What came of sent changes is told first.
  const ended =
    review && withdrawn && ![sending?.act, retry?.act].includes("changes");
  const typed = !!reason.trim();
  const endSaid = useRef<HTMLParagraphElement>(null);
  const hadEnded = useRef(ended);
  useLayoutEffect(() => {
    const before = hadEnded.current;
    hadEnded.current = ended;
    if (!ended || before) return;
    if (!typed) setOpen(false);
    // The focus was on what went away.
    if (document.activeElement === document.body)
      (endSaid.current ?? told())?.focus({ preventScroll: true });
    endSaid.current?.scrollIntoView?.({ block: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when it ends
  }, [ended]);
  const active =
    record.attempt &&
    ["starting", "running", "stopping", "uncertain"].includes(
      record.attempt.status,
    );
  const working =
    active && ["starting", "running"].includes(record.attempt!.status);
  const canStart =
    activation.allowed && !active && !activationBlock(activation);
  const name = instance.name;
  const focusAfterUnlock = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (locked) return;
    focusAfterUnlock.current?.focus();
    focusAfterUnlock.current = null;
  }, [locked]);
  function missing(message: string, element: HTMLElement | null) {
    setInvalid(message);
    if (locked) focusAfterUnlock.current = element;
    else element?.focus();
  }
  function clear(act: Act) {
    setOpen(false);
    setInvalid("");
    setReason("");
    if (info && act === "answer") {
      writeDraft(draftKey);
      setText("");
      setChoice(null);
      files.clear();
      setChanged(false);
    }
  }
  function save(act: Act, resume = false, deferred = false) {
    if ((locked && !deferred) || refreshing) return;
    if (act === "answer" && tooLong)
      return missing(copy.tooLong, field.current);
    if (act === "answer" && files.pending) {
      if (files.failed) files.focusFailure();
      else setQueued({ resume, identity, revision: request!.request_revision });
      return;
    }
    const extra = reason.trim();
    const words = text.trim();
    const picked = choice !== null ? choices[choice] : undefined;
    const statement = choice === -1 ? words : picked;
    const full = [statement, note.trim()].filter(Boolean).join("\n\n");
    if (act === "answer" && !words && !picked && !files.attachments.length)
      return missing(
        choices.length ? copy.emptyChoices : copy.empty,
        field.current,
      );
    if (act === "decide") {
      if (active) return;
      if (choice === null) return missing(copy.chooseDecision, first.current);
      if (!statement) return missing(copy.write, field.current);
      if (textOverflow) return missing(copy.tooLong, field.current);
      if (note.length > 4096 || full.length > 4096)
        return missing(copy.tooLong, noteField.current);
    }
    if (act === "accept" && !checked)
      return missing(copy.unticked, tick.current);
    if ((act === "cannot" || act === "changes") && !extra)
      return missing(
        act === "cannot" ? copy.explain : copy.changeEmpty,
        why.current,
      );
    setInvalid("");
    const operation_id = operationID();
    let action: Submission;
    if (request && (act === "answer" || act === "cannot")) {
      action = {
        act,
        resume,
        id: request.id,
        reply: {
          operation_id,
          expected_request_revision: request.request_revision,
          expected_assignment_revision: request.assignment_revision,
          ...(act === "cannot"
            ? { disposition: "cannot_provide", text: extra }
            : {
                disposition: "supplied",
                text: words || undefined,
                choice: picked,
                sources: files.sources,
              }),
        },
      };
    } else {
      const command: WorkCommand = {
        operation_id,
        expected_revision: record.revision,
        expected_assignment_revision: record.assignment_revision,
        action:
          act === "changes"
            ? "changes_requested"
            : act === "accept"
              ? "accept"
              : act === "decide"
                ? "decide"
                : "input",
      };
      if (act === "accept") {
        command.outcome_id = record.outcome!.id;
        command.evidence_revision = record.outcome!.evidence_revision;
        command.basis = "outcome_statement";
        command.acknowledge_unchecked_sources = true;
      } else if (act === "changes") command.note = extra;
      else {
        command.blocker_id = request?.basis_id ?? record.blocker!.id;
        command.blocker_revision =
          request?.basis_revision ?? record.blocker!.revision;
        command.note = decision ? full : words;
      }
      if (request && (act === "accept" || act === "decide"))
        command.request_basis = {
          id: request.id,
          revision: request.revision,
          request_revision: request.request_revision,
          response_ids: responses.map((r) => r.id),
        };
      action = { act, resume, command };
    }
    void submission.submit(action, () => clear(act));
  }
  const finishUpload = useEffectEvent(() => {
    if (!queued) return;
    if (
      queued.identity !== identity ||
      queued.revision !== request?.request_revision ||
      submission.stale
    ) {
      setQueued(null);
      return;
    }
    if ((files.pending || refreshing) && !files.failed) return;
    setQueued(null);
    if (files.failed) {
      files.focusFailure();
      return;
    }
    if (!sending && !retry && !activation.disabled && !refreshing)
      save("answer", queued.resume, true);
  });
  useEffect(() => {
    if (queued) finishUpload();
  });
  const textOverflow = (info || choice === -1) && text.length > 4096;
  const tooLong = textOverflow || (decision && note.length > 4096);
  const error = (invalid || (!open && tooLong)) && (
    <p
      role="alert"
      className="text-destructive flex items-start gap-2 text-sm"
      id={id + "error"}
    >
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      {invalid || copy.tooLong}
    </p>
  );
  const notice =
    retry || failure ? (
      <p
        data-save-notice
        tabIndex={-1}
        role="alert"
        className="bg-destructive/10 relative rounded-lg p-3 pl-10"
      >
        <TriangleAlert
          aria-hidden
          className="text-destructive absolute top-3 left-3 size-5"
        />
        {retry
          ? retry.act === "answer"
            ? copy.unknownAnswer
            : retry.act === "decide"
              ? copy.unknownDecision
              : copy.unknown
          : failure}
      </p>
    ) : null;
  const retryButton = retry && (
    <Button
      className="w-full md:w-auto"
      disabled={!!sending}
      aria-busy={!!sending}
      onClick={() => void submission.submit(retry, () => clear(retry.act))}
    >
      {pages.retry}
    </Button>
  );
  const readFailure = retryRead && (
    <div className="space-y-1">
      <p role="alert" id={id + "read"}>
        {pages.questionsLoadFailed}
      </p>
      <Button
        variant="outline"
        onClick={() => {
          (open
            ? why.current
            : review
              ? tick.current
              : decision
                ? first.current
                : field.current
          )?.focus();
          retryRead();
        }}
      >
        {pages.retry}
      </Button>
    </div>
  );
  function button(act: Act, label: string, resume = false, secondary = false) {
    const waiting =
      (sending?.act === act && sending.resume === resume) ||
      (act === "answer" && queued?.resume === resume);
    return (
      <Button
        className="h-auto min-w-0 flex-auto px-2 font-semibold whitespace-normal aria-disabled:opacity-50 md:flex-none md:px-4"
        variant={secondary ? "outline" : "default"}
        aria-busy={waiting}
        disabled={locked || refreshing}
        aria-disabled={act === "decide" && active ? true : undefined}
        aria-describedby={
          retryRead && refreshing
            ? id + "read"
            : act === "decide" && active
              ? id + "wait"
              : act === "accept" && !checked
                ? id + "tick"
                : undefined
        }
        onClick={() => save(act, resume)}
      >
        {waiting ? copy.saving : label}
      </Button>
    );
  }
  const restriction = !canStart && !(working && info) && (
    <div id={id + "wait"} className="text-muted-foreground space-y-1 text-sm">
      <p>
        {decision
          ? active
            ? copy.wait(name)
            : copy.noDecisionStart
          : review
            ? copy.noChangesStart
            : copy.noStart}
      </p>
      {!active && <WorkActivation {...activation} reasonOnly />}
    </div>
  );
  const input =
    "block mt-1 min-h-24 w-full rounded-lg border border-input bg-card aria-invalid:border-destructive p-2 text-base font-normal";
  const modal = (
    <Modal
      open={open}
      onOpenChange={(v) => {
        if (!locked) {
          setOpen(v);
          if (!review) setReason("");
          setInvalid("");
        }
      }}
    >
      {!ended && (
        <Trigger asChild>
          <Button
            className={
              review
                ? "h-auto flex-auto px-2 whitespace-normal md:flex-none md:px-4"
                : "text-primary h-auto shrink py-1.5 whitespace-normal"
            }
            variant={review ? "outline" : "ghost"}
            disabled={locked}
          >
            {review ? copy.changes : copy.cant}
          </Button>
        </Trigger>
      )}
      <Content
        {...(mobile ? { side: "bottom" as const } : {})}
        aria-describedby={id + (ended ? "ended" : "help")}
        className="max-h-[95dvh] gap-3 overflow-y-auto p-4 wrap-anywhere"
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          why.current?.focus();
        }}
        onCloseAutoFocus={(e) => {
          if (!ended) return;
          e.preventDefault();
          told()?.focus({ preventScroll: true });
        }}
      >
        <Title className="border-b pb-4">
          {review ? copy.changes : copy.cantTitle}
        </Title>
        <label className="font-semibold">
          {review ? copy.change : copy.why}
          <textarea
            data-theme-part="field"
            ref={why}
            className={input}
            aria-invalid={!!invalid}
            aria-describedby={
              ended
                ? id + "ended"
                : (invalid ? id + "error" : id + "help") +
                  (resultOf === undefined ? "" : ` ${id}once`)
            }
            disabled={locked}
            readOnly={ended}
            maxLength={4096}
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              setInvalid("");
            }}
          />
        </label>
        {ended && (
          <p
            ref={endSaid}
            id={id + "ended"}
            tabIndex={-1}
            role="alert"
            className="text-destructive scroll-my-4"
          >
            {t.synths.refusals["task-withdrawn"]}
          </p>
        )}
        {open && !ended && error}
        {!ended && (
          <p className="text-muted-foreground -mt-2 text-sm" id={id + "help"}>
            {review
              ? copy.changeHelp(name)
              : // Nobody else can open a task that is closed or of a private synth.
                record.open_to_everyone === undefined || record.open_to_everyone
                ? copy.whyHelp(name)
                : copy.whyHelpAlone}
          </p>
        )}
        {!ended && resultOf !== undefined && (
          <p className="text-muted-foreground -mt-2 text-sm" id={id + "once"}>
            {copy.changeOnce(resultOf)}
          </p>
        )}
        {review && !ended && restriction}
        {open && !ended && readFailure}
        {open && !ended && notice}
        <div className="flex flex-wrap justify-end gap-2 border-t pt-3">
          {retryButton ?? (
            <>
              {review && canStart && !ended
                ? button("changes", copy.send, false, true)
                : null}
              <Button
                className="flex-auto md:flex-none"
                variant="outline"
                disabled={locked}
                onClick={() => {
                  setReason("");
                  setInvalid("");
                  setOpen(false);
                }}
              >
                {t.common.cancel}
              </Button>
              {ended
                ? null
                : review
                  ? button(
                      "changes",
                      canStart ? copy.sendResume : copy.changes,
                      canStart,
                    )
                  : button("cannot", t.common.save)}
            </>
          )}
        </div>
      </Content>
    </Modal>
  );
  const unsent = ended && !open && typed && (
    <div className="space-y-2">
      <p role="status">
        {t.synths.refusals["task-withdrawn"]}
        {locale === "zh-CN" ? "" : " "}
        {assignmentPagesTranslations(locale).copyTyped}
      </p>
      <textarea
        data-theme-part="field"
        aria-label={copy.change}
        className={input}
        readOnly
        value={reason}
      />
    </div>
  );
  if (resultOf !== undefined && ended && !open) return unsent || null;
  if (resultOf !== undefined)
    return (
      <div className="space-y-3 border-t pt-3">
        {!open && notice}
        {(open ? undefined : retryButton) ?? modal}
      </div>
    );
  if (review)
    return (
      <div className="space-y-3 border-t pt-2 lg:space-y-2 lg:pt-1">
        <label
          className="control-target flex items-start gap-2"
          id={id + "tick"}
        >
          <input
            ref={tick}
            type="checkbox"
            checked={checked}
            disabled={locked}
            aria-invalid={!!invalid && !open}
            aria-describedby={invalid && !open ? id + "error" : undefined}
            onChange={(e) => {
              setAck(e.target.checked ? record.revision : undefined);
              setInvalid("");
            }}
          />
          {copy.tick}
        </label>
        {!open && error}
        {!open && readFailure}
        {!open && notice}
        <div className="flex flex-wrap gap-2">
          {(open ? undefined : retryButton) ?? (
            <>
              {button("accept", copy.accept)}
              {modal}
            </>
          )}
        </div>
        <p className="text-muted-foreground text-sm">{copy.meaning(name)}</p>
        {unsent}
      </div>
    );
  const radio = (label: string, index: number) => (
    <label
      key={index}
      className="control-target bg-background border-input has-checked:border-primary flex min-h-12 items-center gap-2 rounded-xl border px-2 py-1 font-semibold"
    >
      <input
        ref={index === (choices.length ? 0 : -1) ? first : undefined}
        disabled={locked}
        type="radio"
        name={id}
        checked={choice === index}
        onChange={() => {
          setChoice(index);
          setInvalid("");
        }}
      />
      {label}
    </label>
  );
  const bad =
    !open && (textOverflow || (!!invalid && invalid !== copy.tooLong));
  const badNote =
    note.length > 4096 || (!textOverflow && invalid === copy.tooLong);
  return (
    <div className="space-y-3">
      {(decision || choices.length > 0) && (
        <div
          role="radiogroup"
          aria-labelledby={id}
          aria-describedby={
            invalid === copy.chooseDecision ? id + "error" : undefined
          }
          className="space-y-2"
        >
          <p className="font-semibold" id={id}>
            {decision ? copy.decision : copy.choose}
          </p>
          {choices.map(radio)}
          {decision && radio(copy.other, -1)}
        </div>
      )}
      {info && choice !== null && (
        <Button
          variant="ghost"
          disabled={locked}
          onClick={() => {
            const selected = document.getElementsByName(id)[choice];
            setChoice(null);
            selected?.focus();
          }}
        >
          {copy.clearChoice}
        </Button>
      )}
      {changed && (
        <p
          data-question-changed
          tabIndex={-1}
          role="alert"
          className="relative rounded-lg bg-amber-500/10 p-3 pl-10"
        >
          <TriangleAlert
            aria-hidden
            className="absolute top-3 left-3 size-5 text-amber-800 dark:text-amber-300"
          />
          <strong>{copy.changed(name)}</strong> {copy.kept}
        </p>
      )}
      {(info || choice === -1) && (
        <label className="block font-semibold">
          {info && (choices.length ? copy.extra : copy.answer)}
          <textarea
            data-theme-part="field"
            aria-label={decision ? copy.words : undefined}
            placeholder={decision ? copy.write : undefined}
            ref={field}
            className={input}
            disabled={locked}
            value={text}
            aria-invalid={bad}
            aria-describedby={bad ? id + "error" : undefined}
            onChange={(e) => {
              setText(e.target.value);
              setInvalid("");
              if (info)
                writeDraft(
                  draftKey,
                  e.target.value,
                  changed ? (draft?.question ?? "") : identity,
                );
            }}
          />
        </label>
      )}
      {decision && (
        <label className="block font-semibold">
          {copy.note}
          <textarea
            data-theme-part="field"
            className={input + " min-h-18"}
            rows={2}
            ref={noteField}
            disabled={locked}
            aria-invalid={badNote}
            aria-describedby={badNote ? id + "error" : undefined}
            value={note}
            onChange={(e) => {
              setNote(e.target.value);
              setInvalid("");
            }}
          />
        </label>
      )}
      {!open && error}
      {info && request && (
        <AnswerFiles
          activation={activation}
          files={files}
          waitingForFiles={!!queued}
          locked={locked}
          added={() => setInvalid("")}
        />
      )}
      {restriction}
      {!open && readFailure}
      {!open && notice}
      <div
        className={
          decision
            ? "flex flex-col gap-2 md:flex-row md:flex-wrap"
            : "flex flex-wrap gap-2"
        }
      >
        {(open ? undefined : retryButton) ??
          (canStart ? (
            decision ? (
              <>
                {button("decide", copy.decideResume, true)}
                {holds && button("decide", copy.decideOnly, false, true)}
              </>
            ) : (
              <>
                {button("answer", copy.saveResume, true)}
                {holds && button("answer", copy.saveOnly, false, true)}
              </>
            )
          ) : decision ? (
            button("decide", copy.decide)
          ) : (
            button("answer", copy.save)
          ))}
        {!retry && askEveryone}
      </div>
      {working && info && (
        <p className="text-muted-foreground text-sm">{copy.working(name)}</p>
      )}
      {info &&
        holds &&
        request &&
        responses.at(-1)?.disposition !== "cannot_provide" &&
        (!retry || open) &&
        modal}
    </div>
  );
}
