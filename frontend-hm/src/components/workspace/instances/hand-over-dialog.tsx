"use client";

import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { PeoplePicker } from "@/components/workspace/people-picker";
import { PersonIdentity } from "@/components/workspace/person-identity";
import { InstanceApiError, operationID } from "@/core/agent-instances/api";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { handOver, type SynthView } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";
import type { Person } from "@/core/people/api";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

function shown(person: Person) {
  const name = person.name?.trim();
  return name?.length ? name : person.email;
}

export function HandOverDialog({
  synth,
  onClose,
  changed,
}: {
  synth: Pick<SynthView, "id" | "name" | "before_upgrade">;
  onClose: () => void;
  changed: () => void;
}) {
  const { t } = useI18n();
  const copy = t.synths.handOver;
  const captureSignal = useSpaceActionSignal(synth.id);
  const [person, setPerson] = useState<Person | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [message, setMessage] = useState<string>();
  const lifetime = useFileActionLifetime();
  const operation = useRef<{ operation_id: string; owner_id: string } | null>(
    null,
  );
  const [unconfirmed, setUnconfirmed] = useState(false);

  async function submit() {
    if (busyRef.current || !person) return;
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
      onClose();
      changed();
    } catch (error) {
      if (signal.aborted) return;
      setUnconfirmed(!(error instanceof InstanceApiError));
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
        className="max-h-[90dvh] overflow-y-auto"
        aria-describedby={undefined}
        showCloseButton={!busy}
      >
        <DialogTitle>{copy.title(synth.name)}</DialogTitle>
        <PeoplePicker
          label={copy.choose(synth.name)}
          value={person}
          disabled={busy || unconfirmed}
          onChange={setPerson}
        />
        {person && (
          <div className="space-y-2 text-sm [overflow-wrap:anywhere]">
            <PersonIdentity person={person} />
            <p>{copy.gets(shown(person), synth.name)}</p>
            {synth.before_upgrade && (
              <p>{copy.getsBeforeUpgrade(shown(person))}</p>
            )}
            <p>{copy.youStay(synth.name, shown(person))}</p>
          </div>
        )}
        {message && <p role="alert">{message}</p>}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onClose}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            disabled={busy || !person}
            onClick={() => void submit()}
          >
            {unconfirmed ? t.agentInstances.retry : copy.button}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
