"use client";

import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { WhatItMeans } from "@/components/workspace/tasks/what-it-means";
import { TelegramInstanceNote } from "@/components/workspace/telegram/instance-controls";
import * as api from "@/core/agent-instances/api";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { awaitAbortable } from "@/core/api/abort";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import {
  LifecycleFailure,
  useLifecycleActions,
  useLifecycleModal,
} from "./lifecycle-actions";

export function RenameQuestion({
  returnFocus,
  onClose,
  onRenamed,
}: {
  returnFocus: React.RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  onRenamed: () => void;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t, locale } = useI18n();
  const copy = synthSettingsTranslations(locale);
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const captureSignal = useSpaceActionSignal(instance.id);
  const [name, setName] = useState(instance.name);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const [fieldError, setFieldError] = useState<string>();
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [retry, setRetry] = useState(false);
  const captured = useRef<{ generation: number; name: string } | null>(null);

  async function rename() {
    if (
      busyRef.current ||
      !actions.canManage ||
      actions.pending ||
      actions.busy
    )
      return;
    const value = name.trim();
    if (!captured.current && (!value || Array.from(value).length > 128)) {
      setFieldError(
        value ? t.agentInstances.create.nameInvalid : copy.nameMissing,
      );
      input.current?.focus({ preventScroll: true });
      return;
    }
    captured.current ??= { generation: instance.generation, name: value };
    const request = captured.current;
    const owner = captureSignal();
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    try {
      await awaitAbortable(
        api.renameInstance(
          instance.id,
          request.generation,
          request.name,
          owner,
        ),
        owner,
      );
      owner.throwIfAborted();
      await actions.refresh();
      owner.throwIfAborted();
      onRenamed();
    } catch (failure) {
      if (owner.aborted) return;
      const refused = failure instanceof api.InstanceApiError;
      setUnconfirmed(!refused);
      setRetry(!refused || !failure.reason);
      if (refused) {
        captured.current = null;
        setError(
          synthRefusal(t, failure.reason, {
            name: instance.name,
            isOwner: true,
            owner: t.people.you,
          }) ?? t.agentInstances.operationError,
        );
      } else setError(t.agentInstances.unconfirmed);
    } finally {
      if (!owner.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !busyRef.current && onClose()}
    >
      <DialogContent
        returnFocus={returnFocus}
        aria-describedby={undefined}
        showCloseButton={!busy}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          input.current?.focus({ preventScroll: true });
        }}
      >
        <DialogTitle>{copy.renameTitle}</DialogTitle>
        <form
          id={`${id}-rename`}
          className="min-h-0 space-y-3 overflow-y-auto"
          onSubmit={(event) => {
            event.preventDefault();
            void rename();
          }}
        >
          <label htmlFor={id}>{t.agentInstances.name}</label>
          <Input
            id={id}
            ref={input}
            value={name}
            disabled={busy || unconfirmed}
            aria-invalid={fieldError ? true : undefined}
            aria-describedby={`${id}-help${fieldError ? ` ${id}-invalid` : ""}`}
            onChange={(event) => {
              setName(event.target.value);
              setFieldError(undefined);
              setError(undefined);
              setRetry(false);
            }}
          />
          {fieldError && (
            <p
              id={`${id}-invalid`}
              role="alert"
              className="text-destructive text-sm"
            >
              {fieldError}
            </p>
          )}
          <p id={`${id}-help`} className="text-muted-foreground text-sm">
            {copy.renameHelp}
          </p>
          <TelegramInstanceNote instance={instance} kind="rename" />
          {error && <p role="alert">{error}</p>}
        </form>
        <DialogFooter className="max-md:grid max-md:grid-cols-2">
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onClose}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="submit"
            form={`${id}-rename`}
            disabled={
              busy || actions.busy || actions.pending || !actions.canManage
            }
          >
            {retry ? t.agentInstances.retry : t.common.save}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function PauseConfirmation({
  open,
  close,
  onPaused,
  returnFocus,
}: {
  open: boolean;
  close: () => void;
  onPaused: () => void;
  returnFocus: React.RefObject<HTMLElement | null>;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t, locale } = useI18n();
  const copy = t.agentInstances;
  const words = synthSettingsTranslations(locale);
  const cancel = useRef<HTMLButtonElement>(null);
  const paused = useRef(false);
  const [attempted, setAttempted] = useState(false);
  useLifecycleModal(open);
  const unknown =
    actions.receipt?.phase === "unconfirmed" &&
    actions.receipt.body.action === "suspend";
  const failure = attempted && actions.failure;
  const canRetry =
    unknown || (failure instanceof api.InstanceApiError && !failure.reason);
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !actions.busy) close();
      }}
    >
      <DialogContent
        showCloseButton={!actions.busy}
        returnFocus={returnFocus}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancel.current?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          if (!paused.current || !returnFocus.current) return;
          event.preventDefault();
          returnFocus.current.focus();
        }}
      >
        <DialogTitle>{t.synths.pause.title(instance.name)}</DialogTitle>
        <div className="min-h-0 space-y-3 overflow-y-auto wrap-anywhere">
          <DialogDescription>
            {words.pauseImpact(instance.name)}
          </DialogDescription>
          <WhatItMeans synth={instance.id} />
          <p>{words.pauseHelp}</p>
          {instance.working && <p>{copy.settings.runningNow(instance.name)}</p>}
          {unknown && <p role="alert">{copy.unconfirmed}</p>}
          {!!failure && <LifecycleFailure error={failure} />}
        </div>
        <DialogFooter className="max-md:grid max-md:grid-cols-2">
          <Button
            ref={cancel}
            type="button"
            variant="outline"
            disabled={actions.busy}
            onClick={close}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            disabled={
              actions.busy ||
              !actions.canApply("suspend") ||
              (actions.pending && !unknown)
            }
            onClick={() => {
              setAttempted(true);
              void (
                unknown
                  ? actions.retry()
                  : actions.change({ action: "suspend" })
              ).then((outcome) => {
                if (outcome === "complete") {
                  paused.current = true;
                  onPaused();
                }
                if (outcome === "complete" || outcome === "pending") close();
              });
            }}
          >
            {canRetry ? copy.retry : t.synths.pause.button}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
