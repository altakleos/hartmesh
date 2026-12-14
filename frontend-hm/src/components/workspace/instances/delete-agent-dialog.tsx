"use client";

import { useRouter } from "next/navigation";
import { useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { Input } from "@/components/ui/input";
import { TelegramInstanceNote } from "@/components/workspace/telegram/instance-controls";
import { InstanceApiError } from "@/core/agent-instances/api";
import { useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";

import {
  LifecycleFailure,
  useLifecycleActions,
  useLifecycleModal,
} from "./lifecycle-actions";

export function DeleteAgentDialog({
  open,
  onOpenChange,
  returnFocus,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  returnFocus?: React.RefObject<HTMLElement | null>;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t, locale } = useI18n();
  const copy = t.agentInstances;
  const words = synthSettingsTranslations(locale);
  const branding = useBranding();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const [confirmation, setConfirmation] = useState("");
  const [wrong, setWrong] = useState(false);
  const [attempted, setAttempted] = useState(false);
  useLifecycleModal(open);
  const unknown =
    actions.receipt?.body.action === "delete" &&
    actions.receipt.phase === "unconfirmed";
  const unverified = instance.execution.reason === "space-unverified";
  const failure = attempted && actions.failure;
  const canRetry =
    unknown || (failure instanceof InstanceApiError && !failure.reason);
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!actions.busy) onOpenChange(value);
      }}
    >
      <DialogContent
        showCloseButton={!actions.busy}
        returnFocus={returnFocus}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancel.current?.focus({ preventScroll: true });
        }}
      >
        <DialogTitle>{words.deleteTitle(instance.name)}</DialogTitle>
        <div className="min-h-0 space-y-3 overflow-y-auto wrap-anywhere">
          <DialogDescription>
            {unverified
              ? copy.settings.deleteUnverified(
                  instance.name,
                  branding.providerLabel,
                )
              : words.deleteImpact(instance.name)}
          </DialogDescription>
          <p className="font-semibold">{words.cannotUndo}</p>
          <TelegramInstanceNote instance={instance} kind="delete" />
          {instance.working && <p>{copy.settings.runningNow(instance.name)}</p>}
          <label htmlFor={id}>{words.deleteConfirm}</label>
          <Input
            id={id}
            ref={input}
            value={confirmation}
            disabled={actions.busy || unknown}
            aria-invalid={wrong || undefined}
            aria-describedby={`${id}-name${wrong ? ` ${id}-wrong` : ""}`}
            onChange={(event) => {
              setConfirmation(event.target.value);
              setWrong(false);
            }}
          />
          <p id={`${id}-name`} className="text-muted-foreground text-sm">
            {words.itsName(instance.name)}
          </p>
          {wrong && (
            <p id={`${id}-wrong`} role="alert">
              {words.wrongName(instance.name)}
            </p>
          )}
          {actions.busy && (
            <p role="status">{copy.settings.deleting(instance.name)}</p>
          )}
          {unknown && <p role="alert">{copy.unconfirmed}</p>}
          {!!failure && <LifecycleFailure error={failure} />}
        </div>
        <DialogFooter className="max-md:grid max-md:grid-cols-2">
          <Button
            ref={cancel}
            type="button"
            variant="outline"
            disabled={actions.busy}
            onClick={() => onOpenChange(false)}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={
              actions.busy ||
              !actions.canApply("delete") ||
              (actions.pending && !unknown)
            }
            onClick={() => {
              if (unknown) {
                void actions.retry();
                return;
              }
              if (confirmation !== instance.name) {
                setWrong(true);
                input.current?.focus({ preventScroll: true });
                return;
              }
              setAttempted(true);
              void actions.change({ action: "delete" }).then((outcome) => {
                if (outcome === "pending") onOpenChange(false);
              });
            }}
          >
            {canRetry ? copy.retry : copy.delete}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
/** Page-owned so retrying from another tab can still finish deletion. */
export function DeletedAgentNavigation() {
  const actions = useLifecycleActions();
  const router = useRouter();
  const navigated = useRef<string | undefined>(undefined);
  const applied = actions.lastApplied;
  useLayoutEffect(() => {
    if (
      applied?.body.action !== "delete" ||
      typeof applied.result.space_released !== "boolean" ||
      navigated.current === applied.body.operation_id
    )
      return;
    navigated.current = applied.body.operation_id;
    const agent = applied.result.instance;
    const query = new URLSearchParams({ deleted: agent.name });
    if (!applied.result.space_released && !applied.unverified)
      query.set("clearing", "1");
    const destination = `/workspace/synths?${query}`;
    if (takeWorkspaceDialogDepth()) router.replace(destination);
    else router.push(destination);
  }, [applied, router]);
  return null;
}
