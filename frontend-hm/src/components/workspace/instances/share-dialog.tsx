"use client";

import { useQuery } from "@tanstack/react-query";
import { XIcon } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { PeoplePicker } from "@/components/workspace/people-picker";
import { PersonIdentityById } from "@/components/workspace/person-identity";
import { usePersonNames } from "@/components/workspace/person-name";
import { InstanceApiError } from "@/core/agent-instances/api";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  changeSharing,
  getSharing,
  MAX_SHARED_PEOPLE,
  type ShareResult,
  type SynthPeople,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

interface Named {
  id: string;
  name: string;
}

const READERS = 6;

/** Reads the people of every selected synth, a few at a time. */
async function readPeople(synths: Named[], signal: AbortSignal) {
  const answers: SynthPeople[] = [];
  for (let start = 0; start < synths.length; start += READERS)
    answers.push(
      ...(await Promise.all(
        synths
          .slice(start, start + READERS)
          .map((synth) => awaitAbortable(getSharing(synth.id, signal), signal)),
      )),
    );
  return answers;
}

/** Opened for shared synths of the person only; it changes nobody else's work. */
export function ShareDialog({
  synths,
  onClose,
  changed,
  onCancel,
  onAddToConversation,
  onPeopleAdded,
  returnFocus,
  onCloseAutoFocus,
}: {
  synths: Named[];
  onClose: () => void;
  changed: () => void;
  onCancel?: () => void;
  onAddToConversation?: () => void;
  onPeopleAdded?: (count: number) => void;
  returnFocus?: React.RefObject<HTMLElement | null>;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.share;
  const captureSignal = useSpaceActionSignal();
  const id = useId();
  const [add, setAdd] = useState<string[]>([]);
  const [remove, setRemove] = useState<string[]>([]);
  const [tooMany, setTooMany] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const addToConversationButton = useRef<HTMLButtonElement>(null);
  const [failure, setFailure] = useState<"unconfirmed" | "refused">();
  const [results, setResults] = useState<ShareResult[]>();
  const ids = synths.map((synth) => synth.id);
  const canAddToConversation =
    onAddToConversation !== undefined && countAddedPeople(results) > 0;
  useEffect(() => {
    if (canAddToConversation)
      addToConversationButton.current?.focus({ preventScroll: true });
  }, [canAddToConversation]);
  const sharing = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "sharing",
      ids,
    ],
    queryFn: ({ signal }) => readPeople(synths, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const people = new Map<string, number>();
  for (const answer of sharing.data ?? [])
    for (const person of answer.people)
      people.set(person.user_id, (people.get(person.user_id) ?? 0) + 1);
  const onAll = [...people]
    .filter(([, count]) => count === synths.length)
    .map(([person]) => person);
  const names = usePersonNames([
    ...people.keys(),
    ...add,
    ...(results ?? []).flatMap(
      (result) => result.people?.map((person) => person.user_id) ?? [],
    ),
  ]);
  const nameOf = (person: string) => names.get(person) ?? "…";

  function addPerson(person: string) {
    if (add.includes(person)) return;
    if (add.length >= MAX_SHARED_PEOPLE) {
      setTooMany(true);
      return;
    }
    setRemove(remove.filter((value) => value !== person));
    setAdd([...add, person]);
  }
  function tick(person: string, value: boolean) {
    setTooMany(value && remove.length >= MAX_SHARED_PEOPLE);
    if (!value) setRemove(remove.filter((other) => other !== person));
    else if (remove.length < MAX_SHARED_PEOPLE) {
      setAdd(add.filter((other) => other !== person));
      setRemove([...remove, person]);
    }
  }
  async function apply() {
    if (busyRef.current || (!add.length && !remove.length)) return;
    busyRef.current = true;
    setBusy(true);
    setFailure(undefined);
    const signal = captureSignal();
    try {
      const answer = await awaitAbortable(
        changeSharing({ instance_ids: ids, add, remove }, signal),
        signal,
      );
      signal.throwIfAborted();
      setResults(answer.results);
      onPeopleAdded?.(countAddedPeople(answer.results));
      changed();
    } catch (error) {
      if (!signal.aborted)
        setFailure(
          error instanceof InstanceApiError ? "refused" : "unconfirmed",
        );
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
        className="max-h-[90dvh] overflow-y-auto sm:max-w-xl"
        aria-describedby={undefined}
        showCloseButton={!busy}
        returnFocus={returnFocus}
        onCloseAutoFocus={onCloseAutoFocus}
      >
        <DialogTitle>
          {synths.length === 1
            ? copy.titleOne(synths[0]!.name)
            : copy.titleMany(synths.length)}
        </DialogTitle>
        {results ? (
          <div className="space-y-4">
            {results.map((result) => (
              <ResultBlock
                key={result.instance_id}
                result={result}
                name={
                  synths.find((synth) => synth.id === result.instance_id)
                    ?.name ?? ""
                }
                nameOf={nameOf}
              />
            ))}
          </div>
        ) : (
          <>
            <PeoplePicker
              label={copy.add}
              existingIds={onAll}
              disabled={busy}
              onChange={(person) => addPerson(person.id)}
            />
            {add.length > 0 && (
              <ul className="flex flex-wrap gap-2">
                {add.map((person) => (
                  <li
                    key={person}
                    className="bg-muted flex max-w-full min-w-0 items-center gap-1 rounded-2xl px-3 py-1 text-sm"
                  >
                    <PersonIdentityById id={person} fallback={nameOf(person)} />
                    <button
                      type="button"
                      className="shrink-0"
                      aria-label={`${t.synths.people.remove} ${nameOf(person)}`}
                      disabled={busy}
                      onClick={() =>
                        setAdd(add.filter((value) => value !== person))
                      }
                    >
                      <XIcon className="size-3" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {people.size > 0 && (
              <fieldset className="space-y-2" disabled={busy}>
                <legend className="font-medium">{copy.remove}</legend>
                {[...people].map(([person, count]) => (
                  <label
                    key={person}
                    htmlFor={`${id}-${person}`}
                    className="flex items-center gap-2"
                  >
                    <input
                      id={`${id}-${person}`}
                      type="checkbox"
                      checked={remove.includes(person)}
                      onChange={(event) => tick(person, event.target.checked)}
                    />
                    <PersonIdentityById id={person} fallback={nameOf(person)} />
                    {synths.length > 1 && (
                      <span className="text-muted-foreground shrink-0 text-sm">
                        {copy.onSome(count)}
                      </span>
                    )}
                  </label>
                ))}
              </fieldset>
            )}
            {sharing.isError && (
              <p role="alert">{t.agentInstances.operationError}</p>
            )}
            {tooMany && <p role="alert">{copy.tooManyPeople}</p>}
            <p className="text-sm">{copy.gives}</p>
            {synths.map((synth) => (
              <p key={synth.id} className="text-sm">
                {t.synths.memoryNoticeForOwner(synth.name)}
              </p>
            ))}
            {remove.length > 0 && <p className="text-sm">{copy.removes}</p>}
            {failure && (
              <p role="alert">
                {failure === "unconfirmed"
                  ? t.agentInstances.unconfirmed
                  : t.agentInstances.operationError}
              </p>
            )}
          </>
        )}
        <DialogFooter>
          {results ? (
            <>
              <Button
                type="button"
                variant={canAddToConversation ? "outline" : "default"}
                onClick={onClose}
              >
                {copy.done}
              </Button>
              {canAddToConversation && (
                <Button
                  ref={addToConversationButton}
                  type="button"
                  onClick={onAddToConversation}
                >
                  {t.synths.people.addOneHere}
                </Button>
              )}
            </>
          ) : (
            <>
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={onCancel ?? onClose}
              >
                {t.common.cancel}
              </Button>
              <Button
                type="button"
                disabled={busy || (!add.length && !remove.length)}
                onClick={() => void apply()}
              >
                {failure === "unconfirmed"
                  ? t.agentInstances.retry
                  : copy.apply}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function countAddedPeople(results: ShareResult[] | undefined) {
  return new Set(
    (results ?? []).flatMap((result) =>
      (result.people ?? [])
        .filter(
          (person) => person.change === "add" && person.outcome === "done",
        )
        .map((person) => person.user_id),
    ),
  ).size;
}

function ResultBlock({
  result,
  name,
  nameOf,
}: {
  result: ShareResult;
  name: string;
  nameOf: (person: string) => string;
}) {
  const { t } = useI18n();
  const copy = t.synths.share.result;
  const reader = { name, isOwner: true, owner: t.people.you };
  return (
    <section aria-label={name}>
      <h3 className="font-medium">{name}</h3>
      {result.outcome === "refused" ? (
        <p>
          {synthRefusal(t, result.reason, reader) ??
            t.agentInstances.operationError}
        </p>
      ) : (
        <ul>
          {result.people?.map((person) => {
            const shown = nameOf(person.user_id);
            const text =
              person.outcome === "refused"
                ? (synthRefusal(t, person.reason, reader, {
                    person: shown,
                  }) ?? t.agentInstances.operationError)
                : person.change === "add"
                  ? person.outcome === "done"
                    ? copy.added(shown)
                    : copy.alreadyShared(shown)
                  : person.outcome === "done"
                    ? copy.removed(shown)
                    : copy.notShared(shown);
            return <li key={`${person.change}:${person.user_id}`}>{text}</li>;
          })}
        </ul>
      )}
    </section>
  );
}
