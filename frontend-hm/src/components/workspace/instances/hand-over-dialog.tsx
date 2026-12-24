"use client";

import { ChevronRight } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import { PeoplePicker } from "@/components/workspace/people-picker";
import { PersonIdentity } from "@/components/workspace/person-identity";
import { WhatItMeans } from "@/components/workspace/tasks/what-it-means";
import { InstanceApiError, operationID } from "@/core/agent-instances/api";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { handOver, type SynthView } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import type { Person } from "@/core/people/api";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { useSynthSharing } from "./people-section";

function shown(person: Person) {
  const name = person.name?.trim();
  return name?.length ? name : person.email;
}

export function HandOverDialog({
  synth,
  onClose,
  changed,
  returnFocus,
}: {
  synth: SynthView;
  onClose: () => void;
  changed: () => void;
  returnFocus?: React.RefObject<HTMLElement | null>;
}) {
  const { t, locale } = useI18n();
  const copy = t.synths.handOver;
  const words = synthSettingsTranslations(locale);
  const captureSignal = useSpaceActionSignal(synth.id);
  const [person, setPerson] = useState<Person | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [message, setMessage] = useState<string>();
  const [missing, setMissing] = useState(false);
  const first = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const confirmed = useRef(false);
  const choosingAgain = useRef(false);
  const lifetime = useFileActionLifetime();
  const { query } = useSynthSharing(synth, false);
  const ids = query.data?.people.map(({ user_id }) => user_id) ?? [];
  const directory = usePeople(ids);
  const colleagues = ids.flatMap((id) => {
    const entry = directory.get(id)?.person;
    return entry?.active ? [entry] : [];
  });
  const operation = useRef<{ operation_id: string; owner_id: string } | null>(
    null,
  );
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [retry, setRetry] = useState(false);

  useLayoutEffect(() => {
    if (person) cancel.current?.focus({ preventScroll: true });
    else if (choosingAgain.current) {
      (first.current ?? search.current)?.focus({ preventScroll: true });
      choosingAgain.current = false;
    }
  }, [person]);

  function select(next: Person | null) {
    setMissing(false);
    setMessage(undefined);
    setRetry(false);
    setPerson(next);
  }

  async function submit() {
    if (busyRef.current) return;
    if (!person) {
      setMissing(true);
      (first.current ?? search.current)?.focus({ preventScroll: true });
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setMessage(undefined);
    // Sent again unchanged until its outcome is known.
    operation.current ??= { operation_id: operationID(), owner_id: person.id };
    const signal = captureSignal();
    try {
      await awaitAbortable(
        handOver(synth.id, operation.current, signal),
        signal,
      );
      signal.throwIfAborted();
      operation.current = null;
      // The page shows the synth as someone else's from here on.
      lifetime.toasts.add(toast.success(copy.done(synth.name, shown(person))));
      confirmed.current = true;
      takeWorkspaceDialogDepth();
      onClose();
    } catch (error) {
      if (signal.aborted) return;
      setUnconfirmed(!(error instanceof InstanceApiError));
      setRetry(!(error instanceof InstanceApiError) || !error.reason);
      if (error instanceof InstanceApiError) {
        operation.current = null;
        setMessage(
          synthRefusal(
            t,
            error.reason,
            { name: synth.name, isOwner: true, owner: t.people.you },
            { person: shown(person), extra: error.extra },
          ) ?? t.agentInstances.operationError,
        );
      } else setMessage(t.agentInstances.unconfirmed);
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busyRef.current) onClose();
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        showCloseButton={!busy}
        returnFocus={returnFocus}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancel.current?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          if (!confirmed.current) return;
          event.preventDefault();
          changed();
        }}
      >
        <DialogTitle>{copy.title(synth.name)}</DialogTitle>
        <div className="min-h-0 space-y-3 overflow-y-auto wrap-anywhere">
          {!person && colleagues.length > 0 && <p>{copy.choose(synth.name)}</p>}
          {missing && <p role="alert">{words.chooseOwner}</p>}
          {person ? (
            <div className="space-y-3 text-sm wrap-anywhere">
              <div className="bg-muted rounded-lg p-3">
                <PersonIdentity person={person} withInitials />
              </div>
              <p>{words.handOverGets(shown(person), synth.name)}</p>
              <p>
                <strong>{words.handOverImmediate}</strong> {words.handOverBack}
              </p>
              <WhatItMeans synth={synth.id} to={shown(person)} />
              <p>{words.handOverStays}</p>
              {synth.before_upgrade && (
                <p>{copy.getsBeforeUpgrade(shown(person))}</p>
              )}
              <button
                type="button"
                className="control-target text-primary underline"
                disabled={busy || unconfirmed}
                onClick={() => {
                  choosingAgain.current = true;
                  select(null);
                }}
              >
                {words.chooseSomeoneElse}
              </button>
            </div>
          ) : (
            <>
              {colleagues.length > 0 && (
                <div className="space-y-2">
                  <h3 className="font-medium">{words.peopleItIsSharedWith}</h3>
                  <ul className="space-y-2">
                    {colleagues.map((colleague, index) => (
                      <li key={colleague.id}>
                        <button
                          data-theme-part="card"
                          ref={index === 0 ? first : undefined}
                          type="button"
                          className="control-target hover:bg-muted flex w-full min-w-0 items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left"
                          onClick={() => select(colleague)}
                        >
                          <PersonIdentity person={colleague} withInitials />
                          <ChevronRight
                            aria-hidden
                            className="size-4 shrink-0"
                          />
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <PeoplePicker
                label={
                  colleagues.length > 0
                    ? words.someoneElse
                    : copy.choose(synth.name)
                }
                value={null}
                existingIds={ids}
                inputRef={search}
                onChange={select}
              />
            </>
          )}
          {message && <p role="alert">{message}</p>}
        </div>
        <DialogFooter className="max-md:grid max-md:grid-cols-2">
          <Button
            ref={cancel}
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onClose}
          >
            {t.common.cancel}
          </Button>
          <Button type="button" disabled={busy} onClick={() => void submit()}>
            {retry ? t.agentInstances.retry : copy.button}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
