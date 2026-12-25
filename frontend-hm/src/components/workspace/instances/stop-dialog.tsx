"use client";

import { useRef } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

/** Asks before a synth's work is stopped. */
export function StopDialog({
  open,
  text,
  busy,
  disabled = false,
  close,
  stop,
  focusAfter,
}: {
  open: boolean;
  text: string;
  busy: boolean;
  disabled?: boolean;
  close: () => void;
  stop: () => void;
  /** What has the focus once it closed. */
  focusAfter: () => HTMLElement | null;
}) {
  const { t, locale } = useI18n();
  const copy = t.agentWork;
  const keepWorking = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !busy) close();
      }}
    >
      <DialogContent
        className="overflow-y-auto"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          keepWorking.current?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          focusAfter()?.focus({ preventScroll: true });
        }}
      >
        <DialogTitle className="border-b pb-4">
          {assignmentPagesTranslations(locale).stopTitle}
        </DialogTitle>
        <DialogDescription className="text-foreground text-base">
          {text}
        </DialogDescription>
        <div className="flex flex-wrap gap-2 border-t pt-4 [&>button]:h-auto [&>button]:min-w-min [&>button]:flex-1 [&>button]:break-keep [&>button]:whitespace-normal">
          <Button
            variant="outline"
            ref={keepWorking}
            disabled={busy}
            onClick={close}
          >
            {copy.keepWorking}
          </Button>
          <Button
            disabled={disabled || busy}
            variant="outline"
            className="text-destructive"
            aria-busy={busy}
            onClick={stop}
          >
            {copy.stopNow}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
