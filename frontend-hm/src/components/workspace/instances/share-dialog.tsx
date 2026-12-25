"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, Plus, X } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { StatusBlock } from "@/components/ui/status-block";
import { PeoplePicker } from "@/components/workspace/people-picker";
import { PersonIdentityById } from "@/components/workspace/person-identity";
import { usePersonNames } from "@/components/workspace/person-name";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  changeSharing,
  getSharing,
  MAX_SHARED_PEOPLE,
  type ShareResult,
  type SynthPeople,
  type SynthView,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSynthTasks } from "@/core/features/hooks";
import { useSynthStart } from "@/core/features/synth-start";
import { useI18n } from "@/core/i18n/hooks";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";
import { usePeople } from "@/core/people/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { cn } from "@/lib/utils";

type Named = Pick<SynthView, "id" | "name" | "memory_enabled">;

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

export function ShareDialog({
  synths,
  onClose,
  changed,
  onCancel,
  onAddToConversation,
  onPeopleAdded,
  returnFocus,
  focusAfterChange,
  onCloseAutoFocus,
}: {
  synths: Named[];
  onClose: () => void;
  changed: () => void;
  onCancel?: () => void;
  onAddToConversation?: () => void;
  onPeopleAdded?: (count: number) => void;
  returnFocus?: React.RefObject<HTMLElement | null>;
  focusAfterChange?: React.RefObject<HTMLElement | null>;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const tasks = useSynthTasks();
  const copy = t.synths.share;
  const captureSignal = useSpaceActionSignal();
  const single = synths.length === 1 ? synths[0] : undefined;
  const [add, setAdd] = useState<string[]>([]);
  const [remove, setRemove] = useState<string[]>([]);
  const [tooMany, setTooMany] = useState(false);
  const [busy, setBusy] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [failure, setFailure] = useState<{ bottom: number | undefined }>();
  const hasWayBack = onAddToConversation !== undefined;
  const [results, setResults] = useState<ShareResult[]>();
  const busyRef = useRef(false);
  const panel = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const previous = useRef<HTMLElement>(null);
  const failureBlock = useRef<HTMLDivElement>(null);
  const primaryButton = useRef<HTMLButtonElement>(null);
  const resultButton = useRef<HTMLButtonElement>(null);
  const addHereButton = useRef<HTMLButtonElement>(null);
  const ids = synths.map((synth) => synth.id);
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
  for (const answer of sharing.data ?? []) {
    for (const person of answer.people)
      people.set(person.user_id, (people.get(person.user_id) ?? 0) + 1);
  }
  // An account may have been turned off or on since its name was kept.
  const start = useSynthStart();
  usePeople(start ? [...people.keys()] : [], { anew: "opened" });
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
  const nameOf = (person: string, position?: "sentence") =>
    names.get(person, position) ?? "…";
  const addCount = countAddedPeople(results);
  const hasChange =
    addCount > 0 ||
    (results?.some((result) =>
      result.people?.some((person) => person.outcome === "done"),
    ) ??
      false);
  const inputTitle = single
    ? copy.titleOne(single.name)
    : copy.titleMany(synths.length);
  const primary = !single
    ? copy.apply
    : add.length === 0
      ? t.synths.select.share
      : add.length === 1
        ? copy.shareOnePerson
        : copy.sharePeople(add.length);

  useLayoutEffect(() => {
    if (results)
      (hasWayBack ? addHereButton : resultButton).current?.focus({
        preventScroll: true,
      });
  }, [results, hasWayBack]);
  useLayoutEffect(() => {
    if (!failure || results) return;
    failureBlock.current?.scrollIntoView({ block: "nearest" });
    primaryButton.current?.focus({ preventScroll: true });
  }, [failure, results]);

  function addPerson(person: string) {
    if (add.includes(person)) return;
    if (add.length >= MAX_SHARED_PEOPLE) {
      setTooMany(true);
      return;
    }
    setInvalid(false);
    setTooMany(false);
    setRemove(remove.filter((value) => value !== person));
    setAdd([...add, person]);
  }

  function removeChosen(person: string) {
    setTooMany(false);
    setAdd(add.filter((value) => value !== person));
    field.current?.focus({ preventScroll: true });
  }

  function tick(person: string, value: boolean) {
    if (value && remove.length >= MAX_SHARED_PEOPLE) {
      setTooMany(true);
      return;
    }
    setTooMany(false);
    if (!value) {
      setRemove(remove.filter((other) => other !== person));
    } else {
      setInvalid(false);
      setAdd(add.filter((other) => other !== person));
      setRemove([...remove, person]);
    }
  }

  async function apply() {
    if (busyRef.current) return;
    if (!add.length && !remove.length) {
      setInvalid(true);
      field.current?.focus({ preventScroll: true });
      return;
    }
    busyRef.current = true;
    setBusy(true);
    const bottom = panel.current?.getBoundingClientRect().bottom;
    const roomBelow =
      bottom === undefined ? undefined : window.innerHeight - bottom;
    const signal = captureSignal();
    try {
      const answer = await awaitAbortable(
        changeSharing(
          { instance_ids: ids, add, remove: single ? [] : remove },
          signal,
        ),
        signal,
      );
      signal.throwIfAborted();
      setResults(answer.results);
      onPeopleAdded?.(countAddedPeople(answer.results));
      changed();
    } catch {
      if (!signal.aborted) {
        setFailure({ bottom: roomBelow });
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  function restoreFocus(event: Event) {
    onCloseAutoFocus?.(event);
    if (event.defaultPrevented) return;
    const alternate = hasChange ? focusAfterChange?.current : null;
    const opener = returnFocus ? returnFocus.current : previous.current;
    const destination = [alternate, opener].find(
      (element) => element?.isConnected && element !== document.body,
    );
    if (destination) {
      event.preventDefault();
      destination.focus({ preventScroll: true });
      return;
    }
    const workspace = document.querySelector("#workspace-content");
    const content = workspace?.querySelector("main") ?? workspace;
    const heading = content?.querySelector<HTMLElement>(
      ":is(h1,h2,h3,h4,h5,h6,[role=heading])",
    );
    if (heading) {
      event.preventDefault();
      if (!heading.hasAttribute("tabindex")) heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }

  const formBottom = failure?.bottom;
  const holdFooter = !results && formBottom !== undefined;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busyRef.current) onClose();
      }}
    >
      <DialogContent
        ref={panel}
        className={cn(
          "grid-rows-[auto_minmax(0,1fr)_auto] gap-3 overflow-hidden! [scrollbar-gutter:auto]! md:max-w-[520px]",
          holdFooter &&
            "md:top-auto! md:bottom-[var(--share-form-bottom)]! md:max-h-[calc(100dvh-var(--share-form-bottom)-24px)]! md:transform-[translateX(-50%)]!",
        )}
        style={
          holdFooter
            ? ({
                "--share-form-bottom": `${formBottom}px`,
              } as React.CSSProperties)
            : undefined
        }
        aria-describedby={undefined}
        showCloseButton={!busy}
        onOpenAutoFocus={(event) => {
          previous.current =
            document.activeElement instanceof HTMLElement
              ? document.activeElement
              : null;
          if (field.current) {
            event.preventDefault();
            field.current.focus({ preventScroll: true });
          }
        }}
        onCloseAutoFocus={restoreFocus}
      >
        <DialogHeader className="border-b">
          <DialogTitle className="text-[17px] font-semibold wrap-anywhere">
            {results && hasChange
              ? single
                ? copy.sharedTitle
                : copy.changedTitle
              : inputTitle}
          </DialogTitle>
        </DialogHeader>
        {results ? (
          <div className="min-h-0 min-w-0 space-y-3 overflow-y-auto overscroll-contain py-1">
            {single && addCount > 0 && (
              <StatusBlock
                kind="kept"
                role="status"
                title={copy.sharedCount(single.name, addCount)}
              />
            )}
            {synths.map((synth) => {
              const result = results.find(
                (item) => item.instance_id === synth.id,
              );
              return result ? (
                <ResultBlock
                  key={synth.id}
                  result={result}
                  name={synth.name}
                  showHeading={!single}
                  nameOf={nameOf}
                />
              ) : null;
            })}
          </div>
        ) : (
          <div className="min-h-0 min-w-0 space-y-3 overflow-y-auto overscroll-contain px-1 py-1 text-sm">
            {!single && (
              <p className="text-muted-foreground wrap-anywhere">
                {synths.map((synth) => synth.name).join(" · ")}
              </p>
            )}
            <PeoplePicker
              inputRef={field}
              label={copy.add}
              existingIds={onAll}
              selectedIds={add}
              invalidMessage={
                invalid
                  ? single
                    ? copy.chooseOne
                    : copy.chooseMany
                  : undefined
              }
              disabled={busy}
              onChange={(person) => addPerson(person.id)}
            />
            {add.length > 0 && (
              <ul className="space-y-2">
                {add.map((person) => (
                  <li
                    data-theme-part="card"
                    key={person}
                    className="flex min-w-0 items-center justify-between gap-2 rounded border py-1 pr-1 pl-2"
                  >
                    <PersonIdentityById
                      id={person}
                      fallback={nameOf(person)}
                      withInitials
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={copy.takeOff(nameOf(person))}
                      disabled={busy}
                      onClick={() => removeChosen(person)}
                    >
                      <X aria-hidden="true" />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {!single && people.size > 0 && (
              <fieldset className="min-w-0 space-y-2" disabled={busy}>
                <legend className="mb-2 font-semibold">{copy.remove}</legend>
                {[...people].map(([person, count]) => (
                  <label
                    data-theme-part="card"
                    key={person}
                    className="control-target flex items-center gap-2 rounded border p-2"
                  >
                    <input
                      type="checkbox"
                      aria-label={nameOf(person)}
                      checked={remove.includes(person)}
                      onChange={(event) => tick(person, event.target.checked)}
                    />
                    <PersonIdentityById
                      id={person}
                      fallback={nameOf(person)}
                      withInitials
                      detail={copy.onSome(count, synths.length)}
                    />
                  </label>
                ))}
              </fieldset>
            )}
            <div className="text-muted-foreground space-y-2 text-[13px] leading-5 wrap-anywhere">
              <p>
                {start
                  ? (single ? copy.peopleGetOne : copy.peopleGet)(
                      synths.some((synth) => synth.memory_enabled !== false),
                      tasks,
                    )
                  : tasks
                    ? taskListsTranslations(locale).sharing(single?.name)
                    : single
                      ? copy.givesOne(single.name)
                      : copy.gives}
              </p>
              {remove.length > 0 && <p>{copy.removes}</p>}
              {!start &&
                synths.map((synth) => (
                  <p key={synth.id}>
                    {synth.memory_enabled === false
                      ? t.synths.memoryOffForOwner(synth.name)
                      : t.synths.memoryNoticeForOwner(synth.name)}
                  </p>
                ))}
            </div>
            {tooMany && (
              <p role="alert" className="text-bad">
                {copy.tooManyPeople}
              </p>
            )}
            {sharing.isError && (
              <p role="alert">{t.agentInstances.operationError}</p>
            )}
            {failure && (
              <StatusBlock
                ref={failureBlock}
                kind="failed"
                role="alert"
                title={single ? copy.failedOne(single.name) : copy.failedMany}
              />
            )}
          </div>
        )}
        <DialogFooter
          className={cn(
            "grid border-t md:flex [&>button]:h-auto [&>button]:font-semibold",
            results && !onAddToConversation
              ? "grid-cols-1"
              : "grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]",
          )}
        >
          {results ? (
            <>
              <Button
                ref={resultButton}
                type="button"
                variant={onAddToConversation ? "outline" : "default"}
                onClick={onClose}
              >
                {copy.done}
              </Button>
              {onAddToConversation && (
                <Button
                  ref={addHereButton}
                  type="button"
                  onClick={onAddToConversation}
                  className="h-auto whitespace-normal"
                >
                  <Plus aria-hidden="true" />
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
                ref={primaryButton}
                type="button"
                aria-disabled={busy}
                className="h-auto whitespace-normal"
                onClick={() => void apply()}
              >
                {failure ? (
                  <span className="grid">
                    <span
                      aria-hidden="true"
                      className="invisible col-start-1 row-start-1"
                    >
                      {primary}
                    </span>
                    <span className="col-start-1 row-start-1">
                      {t.agentInstances.retry}
                    </span>
                  </span>
                ) : (
                  primary
                )}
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
  showHeading,
  nameOf,
}: {
  result: ShareResult;
  name: string;
  showHeading: boolean;
  nameOf: (person: string, position?: "sentence") => string;
}) {
  const { t } = useI18n();
  const copy = t.synths.share.result;
  const reader = { name, isOwner: true, owner: t.people.you };
  return (
    <section aria-label={name} className="space-y-2">
      {showHeading && <h3 className="font-medium wrap-anywhere">{name}</h3>}
      {result.outcome === "refused" ? (
        <StatusBlock
          kind="failed"
          role="alert"
          title={
            synthRefusal(t, result.reason, reader) ??
            t.agentInstances.operationError
          }
        />
      ) : (
        <ul className="divide-y">
          {result.people?.map((person) => {
            const shown = nameOf(person.user_id);
            const text =
              person.outcome === "refused"
                ? (synthRefusal(t, person.reason, reader, {
                    person: nameOf(person.user_id, "sentence"),
                  }) ?? t.agentInstances.operationError)
                : person.change === "add"
                  ? person.outcome === "done"
                    ? copy.added
                    : copy.alreadyShared
                  : person.outcome === "done"
                    ? copy.removed
                    : copy.notShared;
            return (
              <li
                key={`${person.change}:${person.user_id}`}
                className="flex min-w-0 items-center justify-between gap-2 py-2"
              >
                <PersonIdentityById
                  id={person.user_id}
                  fallback={shown}
                  withInitials
                  detail={text}
                />
                {person.outcome !== "refused" && (
                  <Check
                    aria-hidden="true"
                    className="text-ok size-4 shrink-0"
                  />
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
