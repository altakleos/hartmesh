"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
  DialogTrigger,
} from "@/components/ui/dialog";
import type { WorkRecord } from "@/core/agent-instances/api";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

export function AssignmentAction({
  action,
  name,
  record,
  disabled,
  error,
  submit,
}: {
  action: "reconcile_mandate" | "cancel" | "reopen";
  error?: string | null;
  name: string;
  record: WorkRecord;
  disabled: boolean;
  submit: (basis: WorkRecord, note: string) => void;
}) {
  const { locale, t } = useI18n();
  const pages = assignmentPagesTranslations(locale);
  const [basis, setBasis] = useState<WorkRecord | null>(null);
  const [note, setNote] = useState("");
  const [invalid, setInvalid] = useState(false);
  const cancel = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const sending = useRef(false);
  const refused = useRef(false);
  useEffect(() => {
    if (error && sending.current) {
      sending.current = false;
      refused.current = true;
      setBasis(null);
    }
  }, [error]);
  const target = basis ?? record;
  const changed = target.brief_changed_at
    ? new Date(target.brief_changed_at)
    : null;
  const question =
    !!target.human_input_request_id ||
    (!!target.blocker && !target.blocker.resolution);
  const withdraw = action === "cancel";
  const reopen = action === "reopen";
  const description = withdraw
    ? [
        target.attempt &&
          ["running", "starting"].includes(target.attempt.status) &&
          pages.withdrawStop(name),
        target.outcome && pages.withdrawResult,
        question && pages.withdrawQuestion,
        pages.withdrawHistory,
      ]
        .filter(Boolean)
        .join(" ")
    : reopen
      ? [
          target.outcome ? pages.reopenResult : pages.reopenEmpty,
          pages.reopenStart(
            target.attempt ? t.agentWork.resume : t.agentWork.activate,
          ),
        ].join(" ")
      : changed && Number.isFinite(changed.getTime())
        ? pages.confirmDated(
            name,
            new Intl.DateTimeFormat(locale, {
              month: "short",
              day: "numeric",
            }).format(changed),
          )
        : pages.confirmUndated(name);
  return (
    <Dialog
      open={!!basis}
      onOpenChange={(open) => {
        if (disabled) return;
        refused.current = false;
        setBasis(open ? record : null);
        setNote("");
        setInvalid(false);
        sending.current = false;
      }}
    >
      <DialogTrigger asChild>
        <Button
          disabled={disabled}
          variant={withdraw || reopen ? "ghost" : "default"}
          className={
            withdraw
              ? "text-destructive justify-start"
              : reopen
                ? "justify-start"
                : "w-full"
          }
        >
          {withdraw
            ? pages.actionWithdraw
            : reopen
              ? pages.actionReopen
              : pages.confirm}
        </Button>
      </DialogTrigger>
      <DialogContent
        onCloseAutoFocus={(event) => {
          if (!refused.current) return;
          refused.current = false;
          const alert = document.querySelector<HTMLElement>(
            "[data-assignment-refusal]",
          );
          if (alert) {
            event.preventDefault();
            alert.focus();
            alert.scrollIntoView?.({ block: "center" });
          }
        }}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (withdraw ? cancel.current : field.current)?.focus({
            preventScroll: true,
          });
        }}
      >
        <DialogTitle className="border-b pb-4 wrap-anywhere">
          {withdraw
            ? pages.withdrawTitle
            : reopen
              ? pages.reopenTitle
              : pages.confirmTitle}
        </DialogTitle>
        <DialogDescription className="text-foreground text-base wrap-anywhere">
          {description}
          {question && !withdraw && !reopen && (
            <span className="mt-2 block">{pages.confirmQuestion(name)}</span>
          )}
        </DialogDescription>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (disabled || sending.current || !basis) return;
            if (!withdraw && !note.trim()) {
              setInvalid(true);
              field.current?.focus();
              return;
            }
            sending.current = true;
            submit(basis, note.trim());
          }}
        >
          {!withdraw && (
            <>
              <label className="block font-semibold">
                {reopen ? pages.why : pages.actionNote}
                <textarea
                  data-theme-part="field"
                  ref={field}
                  className="mt-1 block min-h-24 w-full rounded-lg border p-2 font-normal"
                  maxLength={4096}
                  value={note}
                  aria-invalid={invalid}
                  disabled={disabled}
                  onChange={(event) => {
                    setNote(event.target.value);
                    setInvalid(false);
                  }}
                />
              </label>
              {invalid ? (
                <p role="alert">
                  {reopen ? pages.whyRequired : pages.noteRequired}
                </p>
              ) : (
                <p className="text-muted-foreground -mt-4 text-sm">
                  {pages.kept}
                </p>
              )}
            </>
          )}
          <div className="flex flex-wrap justify-end gap-2 border-t pt-4 [&>button]:h-auto [&>button]:max-w-full [&>button]:min-w-min [&>button]:whitespace-normal max-md:[&>button]:flex-1">
            <Button
              type="button"
              variant="outline"
              ref={cancel}
              disabled={disabled}
              onClick={() => setBasis(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="submit"
              disabled={disabled}
              aria-busy={disabled}
              variant={withdraw ? "destructive" : "default"}
            >
              {withdraw
                ? pages.withdrawButton
                : reopen
                  ? pages.reopenButton
                  : pages.confirm}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
