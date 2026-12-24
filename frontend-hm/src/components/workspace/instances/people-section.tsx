"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { UserRoundPlus } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { PersonIdentity } from "@/components/workspace/person-identity";
import { usePersonNames } from "@/components/workspace/person-name";
import { InstanceApiError } from "@/core/agent-instances/api";
import { dateText } from "@/core/agent-instances/dates";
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
import { useSynthStart } from "@/core/features/synth-start";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import { firstName } from "@/core/people/first-name";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { ShareDialog } from "./share-dialog";

export function useSynthSharing(instance: SynthView, readOnMount = true) {
  const { user } = useAuth();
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
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getSharing(instance.id, signal),
    retry: false,
    staleTime: 0,
    refetchOnMount: readOnMount,
  });
  return { query, key };
}

/** Who owns a shared synth and who it is shared with; a private one has no list. */
export function PeopleSection({
  instance,
  changed,
  withinSettings = false,
}: {
  instance: SynthView;
  changed: () => void;
  withinSettings?: boolean;
}) {
  const { t } = useI18n();
  return instance.sharing === "private" ? (
    <p>{t.synths.private.note}</p>
  ) : (
    <PeopleList
      instance={instance}
      changed={changed}
      withinSettings={withinSettings}
    />
  );
}

function PeopleList({
  instance,
  changed,
  withinSettings,
}: {
  instance: SynthView;
  changed: () => void;
  withinSettings: boolean;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.people;
  const words = synthSettingsTranslations(locale);
  const start = useSynthStart();
  const client = useQueryClient();
  const captureSignal = useSpaceActionSignal(instance.id);
  const owner = isOwner(instance);
  const writable = owner && hasCeiling(user?.permissions, "agents:write");
  const { query: sharing, key } = useSynthSharing(instance);
  const data = !sharing.isError ? sharing.data : undefined;
  const ids = data?.people.map((person) => person.user_id) ?? [];
  const ownerId = data ? data.owner_id : instance.owner_id;
  const peopleIds = [...(ownerId ? [ownerId] : []), ...ids];
  const names = usePersonNames(peopleIds);
  const directory = usePeople(
    peopleIds.filter((person) => person !== user?.id),
  );
  const nameOf = (person: string) => names.get(person) ?? "…";
  function identityOf(person: string): { email: string; name?: string | null } {
    const stored = directory.get(person)?.person;
    return person === user?.id && user?.email
      ? user
      : stored?.active
        ? stored
        : { email: nameOf(person) };
  }
  function firstNameOf(person: string): string | null {
    const stored = directory.get(person)?.person;
    const name = stored?.name?.trim();
    return name?.length ? firstName(name) : (stored?.email ?? null);
  }

  const [removing, setRemoving] = useState<{
    id: string;
    title: string;
    identity: { email: string; name?: string | null };
    /** What to call them, where they still have an account. */
    first: string | null;
  } | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(false);
  const [notice, setNotice] = useState<string>();
  const heading = useRef<HTMLHeadingElement>(null);
  const removeTrigger = useRef<HTMLButtonElement>(null);
  const addTrigger = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const removed = useRef(false);

  async function remove() {
    if (!removing) return;
    if (busyRef.current || !writable) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const { id: person, title: label } = removing;
    const signal = captureSignal();
    try {
      await awaitAbortable(
        removeFromSharing(instance.id, person, signal),
        signal,
      );
      signal.throwIfAborted();
      if (data) {
        client.setQueryData(key, {
          ...data,
          people: data.people.filter((entry) => entry.user_id !== person),
        });
      }
      removed.current = true;
      setRemoving(null);
      setNotice(words.removed(label, instance.name));
      void client.invalidateQueries({ queryKey: key });
      changed();
    } catch (failure) {
      if (!signal.aborted) {
        const refused = failure instanceof InstanceApiError;
        setRetry(!refused || !failure.reason);
        setError(
          refused
            ? (synthRefusal(
                t,
                failure.reason,
                { name: instance.name, isOwner: true, owner: t.people.you },
                { person: label },
              ) ?? t.agentInstances.operationError)
            : t.agentInstances.unconfirmed,
        );
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  const target = removing?.identity;
  return (
    <div className="space-y-3">
      {!withinSettings && (
        <h3 ref={heading} className="text-lg font-medium" tabIndex={-1}>
          {copy.heading}
        </h3>
      )}
      {notice && <p role="status">{notice}</p>}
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
        <ul className="divide-y">
          {ownerId && (
            <li className="flex min-w-0 items-center justify-between gap-3 py-2">
              <PersonIdentity
                person={identityOf(ownerId)}
                withInitials
                showAddress={owner}
                suffix={
                  ownerId === user?.id ? `(${t.people.youInline})` : undefined
                }
              />
              <span className="bg-muted shrink-0 rounded-full border px-2 py-0.5 text-xs font-semibold">
                {copy.ownerTag}
              </span>
            </li>
          )}
          {ids.map((person) => (
            <li
              key={person}
              className="flex min-w-0 items-center justify-between gap-2 py-2"
            >
              <PersonIdentity
                person={identityOf(person)}
                withInitials
                showAddress={owner}
                suffix={
                  person === user?.id ? `(${t.people.youInline})` : undefined
                }
              />
              {writable && (
                <Button
                  type="button"
                  variant="outline"
                  className="shrink-0"
                  aria-label={`${copy.remove} ${nameOf(person)}`}
                  onClick={(event) => {
                    removeTrigger.current = event.currentTarget;
                    removed.current = false;
                    setError(undefined);
                    setRetry(false);
                    setRemoving({
                      id: person,
                      title: names.get(person, "sentence") ?? "…",
                      identity: identityOf(person),
                      first: firstNameOf(person),
                    });
                  }}
                >
                  {copy.remove}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {owner && data && !ids.length && <p>{words.unshared(instance.name)}</p>}
      {!owner && (
        <p
          className={
            ownerId === null ? undefined : "text-muted-foreground text-xs"
          }
        >
          {ownerId === null
            ? copy.readOnlyOwnerless(instance.name)
            : copy.readOnly(nameOf(ownerId), instance.name)}
        </p>
      )}
      {writable && (
        <Button
          type="button"
          ref={addTrigger}
          className="max-md:w-full"
          onClick={() => setAdding(true)}
        >
          <UserRoundPlus aria-hidden />
          {words.addPeople}
        </Button>
      )}
      <Attribution instance={instance} />
      {adding && (
        <ShareDialog
          synths={[instance]}
          onClose={() => setAdding(false)}
          returnFocus={addTrigger}
          changed={() => {
            void client.invalidateQueries({ queryKey: key });
            changed();
          }}
        />
      )}
      <Dialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setRemoving(null);
        }}
      >
        <DialogContent
          returnFocus={removeTrigger}
          showCloseButton={!busy}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            cancel.current?.focus({ preventScroll: true });
          }}
          onCloseAutoFocus={(event) => {
            if (!removed.current) return;
            removed.current = false;
            const title = withinSettings
              ? document.getElementById("synth-settings-heading-people")
              : heading.current;
            if (title) {
              event.preventDefault();
              title.focus({ preventScroll: true });
            }
          }}
        >
          <DialogTitle>
            {target?.name?.trim()
              ? copy.removeTitle(target.name, instance.name)
              : words.removeUnnamed(instance.name)}
          </DialogTitle>
          <div className="min-h-0 space-y-3 overflow-y-auto wrap-anywhere">
            {target && (
              <div className="bg-muted rounded-lg p-3">
                <PersonIdentity person={target} withInitials />
              </div>
            )}
            <DialogDescription>
              {words.removeImpact(instance.name)}
            </DialogDescription>
            {start && removing?.first && instance.memory_enabled !== false && (
              <p>{words.removeKeeps(removing.first)}</p>
            )}
            <p>{words.removeCanShareAgain(instance.name)}</p>
            {error && <p role="alert">{error}</p>}
          </div>
          <DialogFooter className="max-md:grid max-md:grid-cols-2">
            <Button
              ref={cancel}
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
              disabled={busy || !writable}
              onClick={() => void remove()}
            >
              {retry ? t.agentInstances.retry : copy.remove}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Attribution({ instance }: { instance: SynthView }) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const words = synthSettingsTranslations(locale);
  const { header, card } = t.synths;
  const how = instance.owner_set_how;
  const ownerId = instance.owner_id;
  const actorId = instance.owner_set_by;
  const sharerId = instance.shared_by;
  const names = usePersonNames(
    [ownerId, actorId, sharerId].filter((id) => id !== null),
  );
  const admin = user?.system_role === "admin";
  const owner = names.get(ownerId ?? "") ?? "…";
  const subject = names.get(ownerId ?? "", "sentence") ?? owner;
  const actor = actorId
    ? (names.get(actorId, "sentence") ?? "…")
    : admin
      ? words.providerActor
      : null;
  const date = dateText(instance.owner_since, locale);
  const hasAttribution =
    ownerId && (how === "hand-over" || how === "assigned" || how === "changed");
  let ownership: string | null = null;
  if (
    hasAttribution &&
    isOwner(instance) &&
    (!actorId || actorId !== user?.id)
  ) {
    ownership =
      how === "hand-over"
        ? actorId
          ? card.handedBy(actor ?? "…", date)
          : words.handOverWithoutActor(date)
        : actor
          ? card.assignedBy(actor, date)
          : card.assignedWithoutActor(date);
  } else if (hasAttribution && !isOwner(instance)) {
    ownership =
      how === "hand-over"
        ? actor
          ? header.handedOver(actor, instance.name, owner, date)
          : header.handedOverWithoutActor(instance.name, owner, date)
        : actorId === ownerId
          ? header.ownerSetSelf(subject, date)
          : actor
            ? header.ownerSet(actor, owner, date)
            : header.ownerSetWithoutActor(subject, date);
  }
  const sharedBy =
    !isOwner(instance) && sharerId && sharerId !== user?.id
      ? card.sharedBy(
          names.get(sharerId) ?? "…",
          dateText(instance.shared_at, locale),
        )
      : null;
  return (
    <div className="text-muted-foreground space-y-2 text-sm wrap-anywhere empty:hidden">
      {ownership && <p>{ownership}</p>}
      {sharedBy && <p>{sharedBy}</p>}
    </div>
  );
}
