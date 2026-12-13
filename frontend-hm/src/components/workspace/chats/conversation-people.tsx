"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  Info,
  Plus,
  UserRoundPlus,
} from "lucide-react";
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
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import {
  personInitials,
  PersonIdentityById,
} from "@/components/workspace/person-identity";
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
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { cn } from "@/lib/utils";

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
  close: () => void;
  returnFocus?: React.RefObject<HTMLElement | null>;
  startAtAdd?: boolean;
}

type View = "people" | "add" | "confirm" | "share" | "remove";
type FocusTarget =
  | "heading"
  | "add"
  | "cancel"
  | "refusal"
  | "share"
  | "remove";
type AddFailure =
  | { kind: "retry" }
  | { kind: "refused"; reason: string; text: string };

export function ConversationPeople({
  synth,
  threadId,
  kind,
  requesterId,
  people,
  changed,
  removed,
  close,
  returnFocus,
  startAtAdd = false,
}: Props) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const copy = t.synths.people;
  const mayAdd =
    hasCeiling(user?.permissions, "threads:write") &&
    hasCeiling(user?.permissions, "agents:write") &&
    kind === "conversation" &&
    synth.sharing === "shared";
  const [view, setView] = useState<View>(
    startAtAdd && mayAdd ? "add" : "people",
  );
  const [focus, setFocus] = useState<FocusTarget | null>(
    startAtAdd && mayAdd ? "heading" : null,
  );
  const heading = useRef<HTMLHeadingElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const refusalButton = useRef<HTMLButtonElement>(null);
  const shareButton = useRef<HTMLButtonElement>(null);
  const removeButton = useRef<HTMLButtonElement>(null);
  const closing = useRef(false);
  const [chosen, setChosen] = useState<string>();
  const [added, setAdded] = useState<Participant>();
  const [announcingAdded, setAnnouncingAdded] = useState(false);
  const [failure, setFailure] = useState<AddFailure>();
  const [retryBottom, setRetryBottom] = useState<number>();
  const panel = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const captureSignal = useSpaceActionSignal(threadId);
  const owner = isOwner(synth);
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
    enabled: mayAdd && view !== "people",
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const data = sharing.isError ? undefined : sharing.data;
  const participants =
    added && !people.some((person) => person.user_id === added.user_id)
      ? [...people, added]
      : people;
  const ordered = [...participants].sort(
    (a, b) => Number(b.user_id === user?.id) - Number(a.user_id === user?.id),
  );
  const present = new Set(participants.map((person) => person.user_id));
  const options = data
    ? [
        ...(data.owner_id ? [data.owner_id] : []),
        ...data.people.map((person) => person.user_id),
      ].filter((id) => !present.has(id))
    : [];
  const names = usePersonNames(
    [
      ...participants.flatMap((person) => [
        person.user_id,
        ...(person.added_by ? [person.added_by] : []),
      ]),
      ...options,
      ...(synth.owner_id ? [synth.owner_id] : []),
      ...(chosen ? [chosen] : []),
    ],
    true,
  );
  const nameOf = (id: string) => names.get(id) ?? "…";
  const selfName = user?.name?.trim();
  const selfLabel = selfName?.length ? selfName : (user?.email ?? t.people.you);
  const refuses = failure?.kind === "refused";
  const shareFirst = owner && data?.people.length === 0 && options.length === 0;

  function changeView(next: View, target: FocusTarget | null) {
    setView(next);
    setFocus(target);
  }

  function closeSheet() {
    if (busyRef.current) return;
    closing.current = true;
    close();
  }

  function backToAdd(refresh = false, target: FocusTarget = "heading") {
    setChosen(undefined);
    setFailure(undefined);
    setRetryBottom(undefined);
    changeView("add", target);
    if (refresh) void sharing.refetch();
  }

  useLayoutEffect(() => {
    const targets = {
      heading,
      add: addButton,
      cancel: cancelButton,
      refusal: refusalButton,
      share: shareButton,
      remove: removeButton,
    };
    if (focus) targets[focus].current?.focus({ preventScroll: true });
  }, [focus, view]);

  async function addPerson(person: string) {
    if (!mayAdd || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    const bottom = panel.current?.getBoundingClientRect().bottom;
    const roomBelow =
      bottom === undefined ? undefined : window.innerHeight - bottom;
    const signal = captureSignal();
    try {
      const receipt = await awaitAbortable(
        addParticipant(synth.id, threadId, person, signal),
        signal,
      );
      signal.throwIfAborted();
      setAdded(receipt);
      setAnnouncingAdded(true);
      changeView("people", "add");
      changed();
    } catch (error) {
      if (signal.aborted) return;
      const reason =
        error instanceof InstanceApiError ? error.reason : undefined;
      const text = reason
        ? synthRefusal(
            t,
            reason,
            {
              name: synth.name,
              isOwner: owner,
              owner: synth.owner_id === null ? null : nameOf(synth.owner_id),
            },
            { person: nameOf(person) },
          )
        : null;
      if (reason && text) {
        setFailure({ kind: "refused", reason, text });
        setFocus("refusal");
      } else {
        // The retry is still the same action. Grow the desktop dialog above
        // its footer so the next press at the same point reaches the button.
        setRetryBottom(roomBelow);
        setFailure({ kind: "retry" });
      }
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  if (kind === "assignment") return null;

  function restoreOpenerOnClose(event: Event) {
    if (!closing.current) event.preventDefault();
  }

  if (view === "share") {
    return (
      <ShareDialog
        synths={[synth]}
        onClose={closeSheet}
        onCancel={() => backToAdd(false, "share")}
        onAddToConversation={() => backToAdd(true)}
        changed={() => void sharing.refetch()}
        returnFocus={returnFocus}
        onCloseAutoFocus={restoreOpenerOnClose}
      />
    );
  }

  if (view === "remove") {
    return (
      <RemoveConversationDialog
        instance={synth}
        threadId={threadId}
        onClose={() => changeView("people", "remove")}
        onCloseAutoFocus={restoreOpenerOnClose}
        removed={() => {
          closeSheet();
          removed();
        }}
      />
    );
  }

  const openShare = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.currentTarget.focus({ preventScroll: true });
    changeView("share", null);
  };
  const title =
    view === "people"
      ? copy.panelTitle
      : view === "add"
        ? copy.add
        : copy.addTitle;
  const holdConfirmFooter =
    view === "confirm" &&
    failure?.kind === "retry" &&
    retryBottom !== undefined;
  const chosenName = chosen ? nameOf(chosen) : "";
  const refusalTitle =
    failure?.kind === "refused" && failure.reason === "no-access"
      ? copy.cannotAdd(chosenName)
      : undefined;

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) closeSheet();
      }}
    >
      <DialogContent
        ref={panel}
        returnFocus={returnFocus}
        onCloseAutoFocus={restoreOpenerOnClose}
        onOpenAutoFocus={(event) => {
          if (view === "people" && focus !== "remove") return;
          event.preventDefault();
          if (focus === "remove") {
            removeButton.current?.focus({ preventScroll: true });
            return;
          }
          (focus === "share" ? shareButton : heading).current?.focus({
            preventScroll: true,
          });
        }}
        onInteractOutside={(event) => {
          if (busyRef.current) event.preventDefault();
        }}
        aria-describedby={undefined}
        showCloseButton={!busy}
        className={cn(
          "gap-3 md:max-w-[512px]",
          holdConfirmFooter &&
            "md:top-auto! md:bottom-[var(--add-question-bottom)]! md:max-h-[calc(100dvh-var(--add-question-bottom)-24px)]! md:transform-[translateX(-50%)]!",
        )}
        style={
          holdConfirmFooter
            ? ({
                "--add-question-bottom": `${retryBottom}px`,
              } as React.CSSProperties)
            : undefined
        }
      >
        <DialogHeader className="flex-row items-center gap-2 border-b">
          {view !== "people" && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={copy.back}
              disabled={busy}
              onClick={() => {
                if (view === "add") changeView("people", "add");
                else backToAdd(refuses);
              }}
            >
              <ChevronLeft aria-hidden="true" />
            </Button>
          )}
          <DialogTitle
            ref={heading}
            tabIndex={-1}
            className="text-base break-words"
          >
            {title}
          </DialogTitle>
        </DialogHeader>
        {view === "people" && (
          <>
            {announcingAdded && added && (
              <StatusBlock
                kind="kept"
                className="[&_strong]:font-bold"
                role="status"
                inlineTitle
                title={copy.added(nameOf(added.user_id))}
              >
                {copy.addedHelp}
              </StatusBlock>
            )}
            <ul className="divide-y">
              {ordered.map((person) => (
                <li
                  key={person.user_id}
                  className="flex min-w-0 items-center gap-3 py-2"
                >
                  <PersonCircle
                    label={
                      person.user_id === user?.id
                        ? selfLabel
                        : nameOf(person.user_id)
                    }
                  />
                  <div className="min-w-0">
                    <PersonIdentityById
                      id={person.user_id}
                      fallback={
                        person.user_id === user?.id
                          ? t.people.you
                          : nameOf(person.user_id)
                      }
                      suffix={
                        person.user_id === user?.id
                          ? t.chatHeader.you
                          : undefined
                      }
                    />
                    <p className="text-muted-foreground text-sm wrap-anywhere">
                      {person.user_id === requesterId
                        ? copy.started
                        : person.added_by
                          ? copy.addedBy(
                              nameOf(person.added_by),
                              dateText(person.added_at, locale),
                            )
                          : copy.since(dateText(person.added_at, locale))}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
            {kind === "telegram" && <p>{copy.telegramOnly(synth.name)}</p>}
            <DialogFooter className="flex-col border-t md:flex-row">
              {mayRemoveConversation(
                user?.permissions,
                kind === "telegram" ||
                  participants.every((person) => person.user_id === user?.id),
              ) && (
                <Button
                  type="button"
                  variant="outline"
                  ref={removeButton}
                  onClick={() => changeView("remove", null)}
                >
                  {t.synths.conversation.removeFromList}
                </Button>
              )}
              {mayAdd && (
                <Button
                  ref={addButton}
                  type="button"
                  onClick={() => {
                    setAnnouncingAdded(false);
                    backToAdd();
                  }}
                >
                  <Plus aria-hidden="true" />
                  {copy.add}
                </Button>
              )}
            </DialogFooter>
          </>
        )}
        {view === "add" && (
          <>
            {sharing.isPending ? (
              <p role="status">{t.common.loading}</p>
            ) : !data ? (
              <p role="alert">{t.agentInstances.operationError}</p>
            ) : (
              <>
                {options.length ? (
                  <>
                    <p className="text-muted-foreground text-sm">
                      {copy.addHint(synth.name)}
                    </p>
                    <ul className="space-y-2">
                      {options.map((id) => (
                        <li key={id}>
                          <Button
                            type="button"
                            variant="outline"
                            className="h-auto w-full justify-start gap-3 py-2 whitespace-normal"
                            onClick={() => {
                              setFailure(undefined);
                              setChosen(id);
                              changeView("confirm", "cancel");
                            }}
                          >
                            <PersonCircle label={nameOf(id)} />
                            <PersonIdentityById id={id} fallback={nameOf(id)} />
                            <ChevronRight
                              aria-hidden="true"
                              className="ml-auto"
                            />
                          </Button>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <div className="bg-accent text-foreground flex min-w-0 items-start gap-2 rounded-[var(--card-radius)] p-3 text-sm">
                    <Info
                      aria-hidden="true"
                      className="text-primary mt-0.5 size-4 shrink-0"
                    />
                    <div className="min-w-0 wrap-anywhere">
                      <p>
                        <strong>
                          {shareFirst
                            ? copy.nobodyCanUse(synth.name)
                            : copy.addNone(synth.name)}
                        </strong>
                        {shareFirst && <> {copy.shareFirst(synth.name)}</>}
                      </p>
                      {shareFirst && (
                        <Button
                          ref={shareButton}
                          type="button"
                          className="mt-2"
                          onClick={openShare}
                        >
                          <UserRoundPlus aria-hidden="true" />
                          {copy.shareThis}
                        </Button>
                      )}
                    </div>
                  </div>
                )}
                {owner ? (
                  !shareFirst && (
                    <Button
                      ref={shareButton}
                      type="button"
                      variant="outline"
                      className="justify-self-start"
                      onClick={openShare}
                    >
                      <UserRoundPlus aria-hidden="true" />
                      {copy.shareSomeoneElse}
                    </Button>
                  )
                ) : (
                  <p className="text-muted-foreground text-sm wrap-anywhere">
                    {synth.owner_id
                      ? copy.onlyOwnerCanShare(
                          nameOf(synth.owner_id),
                          synth.name,
                        )
                      : copy.ownerlessCannotShare(synth.name)}
                  </p>
                )}
              </>
            )}
          </>
        )}
        {view === "confirm" && chosen && (
          <>
            <div className="bg-muted flex min-w-0 items-center gap-3 rounded-[var(--card-radius)] border p-3">
              <PersonCircle label={chosenName} />
              <PersonIdentityById id={chosen} fallback={chosenName} />
            </div>
            {failure && (
              <StatusBlock
                kind="failed"
                className="[&_strong]:font-bold"
                role="alert"
                inlineTitle={
                  failure.kind === "retry" || refusalTitle !== undefined
                }
                title={
                  failure.kind === "retry"
                    ? copy.addFailed(chosenName)
                    : (refusalTitle ?? failure.text)
                }
              >
                {failure.kind === "retry"
                  ? copy.addRetry
                  : refusalTitle &&
                    failure.text.slice(refusalTitle.length).trimStart()}
              </StatusBlock>
            )}
            {!refuses && (
              <div className="space-y-2 text-sm wrap-anywhere">
                <p>{copy.addWarning(chosenName)}</p>
                <p>
                  <strong>{copy.cannotUndo}</strong> {copy.cannotUndoHelp}
                </p>
              </div>
            )}
            <DialogFooter className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.8fr)] border-t md:flex">
              {refuses ? (
                <Button
                  ref={refusalButton}
                  type="button"
                  className="col-span-2"
                  onClick={() => backToAdd(true)}
                >
                  {copy.backToList}
                </Button>
              ) : (
                <>
                  <Button
                    ref={cancelButton}
                    type="button"
                    variant="outline"
                    disabled={busy}
                    onClick={closeSheet}
                  >
                    {t.common.cancel}
                  </Button>
                  <Button
                    type="button"
                    aria-disabled={busy}
                    onClick={() => void addPerson(chosen)}
                  >
                    {failure?.kind === "retry" ? (
                      <span className="grid">
                        <span
                          aria-hidden="true"
                          className="invisible col-start-1 row-start-1"
                        >
                          {copy.addSubmit}
                        </span>
                        <span className="col-start-1 row-start-1">
                          {t.agentInstances.retry}
                        </span>
                      </span>
                    ) : (
                      copy.addSubmit
                    )}
                  </Button>
                </>
              )}
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function PersonCircle({ label }: { label: string }) {
  return (
    <span
      aria-hidden="true"
      className="bg-primary text-primary-foreground grid size-8 shrink-0 place-items-center rounded-full text-xs font-semibold"
    >
      {personInitials(label)}
    </span>
  );
}
