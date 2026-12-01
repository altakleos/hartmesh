"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { usePersonNames } from "@/components/workspace/person-name";
import { InstanceApiError } from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  getSharing,
  isOwner,
  removeFromSharing,
  type SynthView,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { HandOverDialog } from "./hand-over-dialog";

/** Who owns a shared synth and who it is shared with; a private one has no list. */
export function PeopleSection({
  instance,
  changed,
}: {
  instance: SynthView;
  changed: () => void;
}) {
  const { t } = useI18n();
  return instance.sharing === "private" ? (
    <p>{t.synths.private.note}</p>
  ) : (
    <PeopleList instance={instance} changed={changed} />
  );
}

function PeopleList({
  instance,
  changed,
}: {
  instance: SynthView;
  changed: () => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.people;
  const client = useQueryClient();
  const captureSignal = useSpaceActionSignal(instance.id);
  const owner = isOwner(instance);
  const writable = owner && hasCeiling(user?.permissions, "agents:write");
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance.id,
    "people",
    instance.access,
    instance.owner_id,
    instance.shared_count,
  ];
  const sharing = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getSharing(instance.id, signal),
    retry: false,
    staleTime: 0,
  });
  const data = !sharing.isError ? sharing.data : undefined;
  const ids = data?.people.map((person) => person.user_id) ?? [];
  const ownerId = data ? data.owner_id : instance.owner_id;
  const names = usePersonNames([...(ownerId ? [ownerId] : []), ...ids]);
  const people = usePeople(owner ? ids : []);
  const nameOf = (person: string) => names.get(person) ?? "…";
  const [removing, setRemoving] = useState<string | null>(null);
  const [handing, setHanding] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();

  async function remove(person: string) {
    if (busyRef.current || !writable) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    try {
      await awaitAbortable(
        removeFromSharing(instance.id, person, signal),
        signal,
      );
      signal.throwIfAborted();
      setRemoving(null);
      await client.invalidateQueries({ queryKey: key });
      changed();
    } catch (failure) {
      if (!signal.aborted)
        setError(
          failure instanceof InstanceApiError
            ? (synthRefusal(
                t,
                failure.reason,
                { name: instance.name, isOwner: true, owner: t.people.you },
                { person: nameOf(person) },
              ) ?? t.agentInstances.operationError)
            : t.agentInstances.unconfirmed,
        );
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <div className="space-y-3">
      <h3 className="text-lg font-medium">{copy.heading}</h3>
      {sharing.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : !data ? (
        <div role="alert">
          <p>{t.agentInstances.operationError}</p>
          <Button type="button" onClick={() => void sharing.refetch()}>
            {t.agentInstances.refresh}
          </Button>
        </div>
      ) : (
        <ul className="space-y-2">
          {ownerId && (
            <li className="flex items-center gap-2 rounded border p-2">
              <span>{nameOf(ownerId)}</span>
              <span className="text-muted-foreground text-sm">
                {copy.ownerTag}
              </span>
            </li>
          )}
          {ids.map((person) => (
            <li
              key={person}
              className="flex items-center justify-between gap-2 rounded border p-2"
            >
              <span>
                <span className="block">{nameOf(person)}</span>
                {owner && people.get(person)?.person && (
                  <span className="text-muted-foreground text-sm">
                    {people.get(person)?.person?.email}
                  </span>
                )}
              </span>
              {writable && (
                <Button
                  type="button"
                  variant="outline"
                  aria-label={`${copy.remove} ${nameOf(person)}`}
                  onClick={() => {
                    setError(undefined);
                    setRemoving(person);
                  }}
                >
                  {copy.remove}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {owner && data && !ids.length && <p>{copy.none(instance.name)}</p>}
      {!owner && (
        <p>
          {ownerId === null
            ? copy.readOnlyOwnerless(instance.name)
            : copy.readOnly(nameOf(ownerId), instance.name)}
        </p>
      )}
      {writable && (
        <Button
          type="button"
          variant="outline"
          onClick={() => setHanding(true)}
        >
          {t.synths.handOver.button}
        </Button>
      )}
      {handing && (
        <HandOverDialog
          synth={instance}
          onClose={() => setHanding(false)}
          changed={changed}
        />
      )}
      <Dialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setRemoving(null);
        }}
      >
        <DialogContent showCloseButton={!busy}>
          <DialogTitle>
            {copy.removeTitle(removing ? nameOf(removing) : "", instance.name)}
          </DialogTitle>
          <DialogDescription>{t.synths.share.removes}</DialogDescription>
          {error && <p role="alert">{error}</p>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setRemoving(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              onClick={() => removing && void remove(removing)}
            >
              {copy.remove}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
