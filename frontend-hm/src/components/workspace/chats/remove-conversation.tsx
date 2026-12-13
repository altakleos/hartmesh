"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { InstanceApiError } from "@/core/agent-instances/api";
import { CONVERSATION_PEOPLE } from "@/core/agent-instances/conversation-details";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import {
  deleteConversation,
  getParticipants,
  leaveConversation,
  type Participants,
} from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { INFINITE_THREADS_QUERY_KEY_PREFIX } from "@/core/threads/hooks";

export function mayRemoveConversation(
  permissions: readonly string[] | undefined | null,
  last: boolean,
) {
  return last
    ? hasCeiling(permissions, "threads:delete")
    : hasCeiling(permissions, "threads:write") &&
        hasCeiling(permissions, "agents:write");
}

/**
 * One action: it takes the conversation off the person's lists while others
 * remain in it, and deletes it when the person is the last one.
 */
export function RemoveConversationDialog({
  instance,
  threadId,
  onClose,
  removed,
  onCloseAutoFocus,
}: {
  instance: { id: string; name: string };
  threadId: string;
  onClose: () => void;
  removed: () => void;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.conversation;
  const client = useQueryClient();
  const captureSignal = useSpaceActionSignal(threadId);
  const [people, setPeople] = useState<Participants | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [message, setMessage] = useState<string>();
  const readAgain = useRef<() => Promise<void>>(async () => undefined);
  readAgain.current = async () => {
    const signal = captureSignal();
    try {
      const answer = await awaitAbortable(
        getParticipants(instance.id, threadId, signal),
        signal,
      );
      if (!signal.aborted) setPeople(answer);
    } catch (error) {
      if (!signal.aborted)
        setMessage(
          error instanceof InstanceApiError && error.status === 404
            ? copy.unavailable
            : t.agentInstances.operationError,
        );
    }
  };
  useEffect(() => {
    void readAgain.current();
  }, [instance.id, threadId]);
  const last =
    people?.kind === "telegram" ||
    people?.participants.every((person) => person.user_id === user?.id) ===
      true;

  async function remove() {
    if (busyRef.current || !people) return;
    busyRef.current = true;
    setBusy(true);
    setMessage(undefined);
    const signal = captureSignal();
    try {
      await awaitAbortable(
        last
          ? deleteConversation(threadId, signal)
          : leaveConversation(instance.id, threadId, signal),
        signal,
      );
      signal.throwIfAborted();
      void client.invalidateQueries({
        queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      });
      void client.invalidateQueries({ queryKey: ["threads", "search"] });
      void client.invalidateQueries({ queryKey: ["agent-instances"] });
      void client.invalidateQueries({ queryKey: [CONVERSATION_PEOPLE] });
      removed();
    } catch (error) {
      if (signal.aborted) return;
      const refused = error instanceof InstanceApiError ? error : null;
      setMessage(
        refused === null
          ? t.agentInstances.unconfirmed
          : refused.status === 409 && refused.reason === undefined
            ? copy.removeBusy
            : refused.status === 404
              ? copy.unavailable
              : (synthRefusal(t, refused.reason, {
                  name: instance.name,
                  isOwner: false,
                  owner: null,
                }) ?? t.agentInstances.operationError),
      );
      // Someone joined meanwhile: the form of the question follows.
      if (refused?.reason === "not-alone") await readAgain.current();
    } finally {
      if (!signal.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }

  const cancelButton = useRef<HTMLButtonElement>(null);

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busyRef.current) onClose();
      }}
    >
      <DialogContent
        showCloseButton={!busy}
        role="alertdialog"
        onCloseAutoFocus={onCloseAutoFocus}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          cancelButton.current?.focus();
        }}
      >
        <DialogTitle>{copy.removeTitle}</DialogTitle>
        <DialogDescription>
          {people === null
            ? t.common.loading
            : last
              ? copy.removeBodyLast
              : copy.removeBody}
        </DialogDescription>
        {message && <p role="alert">{message}</p>}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            ref={cancelButton}
            disabled={busy}
            onClick={onClose}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={
              busy ||
              people === null ||
              people.kind === "assignment" ||
              !mayRemoveConversation(user?.permissions, last)
            }
            onClick={() => void remove()}
          >
            {copy.removeFromList}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
