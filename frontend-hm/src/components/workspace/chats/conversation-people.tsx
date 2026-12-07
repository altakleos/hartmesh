"use client";

import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { PersonIdentityById } from "@/components/workspace/person-identity";
import { usePersonNames } from "@/components/workspace/person-name";
import { InstanceApiError } from "@/core/agent-instances/api";
import { dateText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  addParticipant,
  getSharing,
  isOwner,
  type ConversationKind,
  type Participant,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { PeopleLine } from "./people-line";
import {
  mayRemoveConversation,
  RemoveConversationDialog,
} from "./remove-conversation";

interface Props {
  synth: SynthDetail;
  threadId: string;
  kind: ConversationKind;
  requesterId: string | null;
  people: Participant[];
  changed: () => void;
  removed: () => void;
}

/** The people line of the header; it opens the panel with who is in the conversation. */
export function ConversationPeople(props: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  if (props.kind === "assignment") return null;
  return (
    <>
      <button
        type="button"
        className="min-w-0 text-left [overflow-wrap:anywhere] underline underline-offset-2"
        aria-label={t.synths.people.panelTitle}
        onClick={() => setOpen(true)}
      >
        <PeopleLine
          ids={props.people.map((person) => person.user_id)}
          count={props.people.length}
        />
      </button>
      {open && <PeoplePanel {...props} close={() => setOpen(false)} />}
    </>
  );
}

function PeoplePanel({
  synth,
  threadId,
  kind,
  requesterId,
  people,
  changed,
  removed,
  close,
}: Props & { close: () => void }) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.people;
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState(false);
  const ordered = [...people].sort(
    (a, b) => Number(b.user_id === user?.id) - Number(a.user_id === user?.id),
  );
  const names = usePersonNames(
    people.flatMap((person) => [
      person.user_id,
      ...(person.added_by ? [person.added_by] : []),
    ]),
  );
  const nameOf = (id: string) => names.get(id) ?? "…";
  const mayWrite = hasCeiling(user?.permissions, "threads:write");
  const mayAdd =
    mayWrite &&
    hasCeiling(user?.permissions, "agents:write") &&
    kind === "conversation" &&
    synth.sharing === "shared";
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogTitle>{copy.panelTitle}</DialogTitle>
        <ul className="space-y-2">
          {ordered.map((person) => (
            <li key={person.user_id} className="rounded border p-2">
              <PersonIdentityById
                id={person.user_id}
                fallback={nameOf(person.user_id)}
              />
              <p className="text-muted-foreground text-sm">
                {person.user_id === requesterId
                  ? copy.started
                  : person.added_by
                    ? copy.addedBy(
                        nameOf(person.added_by),
                        dateText(person.added_at, locale),
                      )
                    : copy.since(dateText(person.added_at, locale))}
              </p>
            </li>
          ))}
        </ul>
        {kind === "telegram" && <p>{copy.telegramOnly(synth.name)}</p>}
        {adding && (
          <AddPerson
            synth={synth}
            threadId={threadId}
            present={people.map((person) => person.user_id)}
            done={() => {
              setAdding(false);
              changed();
            }}
          />
        )}
        <DialogFooter>
          {mayAdd && !adding && (
            <Button
              type="button"
              variant="outline"
              onClick={() => setAdding(true)}
            >
              {copy.add}
            </Button>
          )}
          {mayRemoveConversation(
            user?.permissions,
            kind === "telegram" ||
              people.every((person) => person.user_id === user?.id),
          ) && (
            <Button
              type="button"
              variant="outline"
              onClick={() => setRemoving(true)}
            >
              {t.synths.conversation.removeFromList}
            </Button>
          )}
        </DialogFooter>
        {removing && (
          <RemoveConversationDialog
            instance={synth}
            threadId={threadId}
            onClose={() => setRemoving(false)}
            removed={() => {
              setRemoving(false);
              close();
              removed();
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Chooses among the people with access to the synth who are not in it yet. */
function AddPerson({
  synth,
  threadId,
  present,
  done,
}: {
  synth: SynthDetail;
  threadId: string;
  present: string[];
  done: () => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.people;
  const captureSignal = useSpaceActionSignal(threadId);
  const [chosen, setChosen] = useState<string | null>(null);
  const chosenPerson = usePeople(chosen ? [chosen] : []).get(
    chosen ?? "",
  )?.person;
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const sharing = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      synth.id,
      "people",
      "conversation",
    ],
    queryFn: ({ signal }) => getSharing(synth.id, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const data = sharing.isError ? undefined : sharing.data;
  const options = data
    ? [
        ...(data.owner_id ? [data.owner_id] : []),
        ...data.people.map((person) => person.user_id),
      ].filter((id) => !present.includes(id))
    : [];
  const names = usePersonNames([
    ...options,
    ...(synth.owner_id ? [synth.owner_id] : []),
  ]);
  const nameOf = (id: string) => names.get(id) ?? "…";

  async function add(person: string) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    const signal = captureSignal();
    try {
      await awaitAbortable(
        addParticipant(synth.id, threadId, person, signal),
        signal,
      );
      signal.throwIfAborted();
      done();
    } catch (failure) {
      if (!signal.aborted)
        setError(
          failure instanceof InstanceApiError
            ? (synthRefusal(
                t,
                failure.reason,
                {
                  name: synth.name,
                  isOwner: isOwner(synth),
                  owner:
                    synth.owner_id === null ? null : nameOf(synth.owner_id),
                },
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

  if (sharing.isPending) return <p role="status">{t.common.loading}</p>;
  if (!data) return <p role="alert">{t.agentInstances.operationError}</p>;
  if (!options.length) return <p>{copy.addNone(synth.name)}</p>;
  return (
    <section className="space-y-2" aria-label={copy.add}>
      <p className="text-muted-foreground text-sm">
        {copy.addHint(synth.name)}
      </p>
      <ul className="space-y-1">
        {options.map((id) => (
          <li key={id}>
            <Button
              type="button"
              variant="outline"
              className="h-auto w-full justify-start"
              onClick={() => {
                setError(undefined);
                setChosen(id);
              }}
            >
              <PersonIdentityById id={id} fallback={nameOf(id)} />
            </Button>
          </li>
        ))}
      </ul>
      <Dialog
        open={chosen !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setChosen(null);
        }}
      >
        <DialogContent
          className="[overflow-wrap:anywhere]"
          showCloseButton={!busy}
        >
          <DialogTitle>
            {copy.addTitle(chosen ? nameOf(chosen) : "")}
          </DialogTitle>
          <DialogDescription>
            {chosenPerson?.name?.trim() && (
              <span className="mb-2 block">{chosenPerson.email}</span>
            )}
            {copy.addWarning(chosen ? nameOf(chosen) : "")}
          </DialogDescription>
          {error && <p role="alert">{error}</p>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setChosen(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              type="button"
              disabled={busy}
              onClick={() => chosen && void add(chosen)}
            >
              {copy.addSubmit(chosen ? nameOf(chosen) : "")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
