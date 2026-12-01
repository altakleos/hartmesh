"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import * as api from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  createSynth,
  type CreateSynth,
  type SynthView,
} from "@/core/agent-instances/synths";
import {
  clearCreation,
  rememberCreation,
} from "@/core/agent-instances/unfinished";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import {
  BriefStep,
  EMPTY_DRAFT,
  MAX_BRIEF,
  type BriefDraft,
} from "./brief-step";
import {
  CreationFailureNotice,
  isFinalRefusal,
  type CreationFailure,
} from "./creation-failure";

interface CreateProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onNoStorage?: () => void;
  providerName?: string | null;
  supportURL?: string | null;
}

export function CreateSynthDialog(props: CreateProps) {
  const { user } = useAuth();
  // Closing or changing authority retires every draft and in-flight callback.
  return props.open ? (
    <CreationDialog
      key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}`}
      {...props}
    />
  ) : null;
}

function CreationDialog({
  onOpenChange,
  onNoStorage,
  providerName,
  supportURL,
}: CreateProps) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.create;
  const feature = useAgentInstances();
  const captureSignal = useSpaceActionSignal();
  const queryClient = useQueryClient();
  const router = useRouter();
  const [draft, setDraft] = useState<BriefDraft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [slow, setSlow] = useState(false);
  const [failure, setFailure] = useState<CreationFailure>();
  // The same request is sent again until its outcome is known.
  const pending = useRef<CreateSynth | null>(null);
  const conversationID = useRef<string | null>(null);
  const typed = draft.name.trim();
  const name = pending.current?.name ?? typed;
  const canCreate =
    !!user &&
    hasCeiling(user.permissions, "agents:write") &&
    feature.known &&
    feature.enabled &&
    feature.execution === "ready";
  const length = Array.from(typed).length;
  const valid =
    length > 0 &&
    length <= 128 &&
    draft.sharing !== null &&
    Array.from(draft.brief).length <= MAX_BRIEF;

  useEffect(() => {
    if (!busy) {
      setSlow(false);
      return;
    }
    const timer = setTimeout(() => setSlow(true), 10_000);
    return () => clearTimeout(timer);
  }, [busy]);

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["features"] });
    void queryClient.invalidateQueries({ queryKey: ["agent-instances"] });
  }
  async function submit() {
    if (busyRef.current || !canCreate || !user || (!pending.current && !valid))
      return;
    busyRef.current = true;
    setBusy(true);
    setFailure(undefined);
    const signal = captureSignal();
    let created: SynthView | undefined;
    try {
      if (!pending.current) {
        pending.current = {
          creation_id: api.operationID(),
          name: typed,
          sharing: draft.sharing!,
          brief: draft.brief,
          ...(draft.role
            ? {
                settings: {
                  description: draft.role.description,
                  skills: draft.role.skills,
                  ...(draft.role.work_policy
                    ? { work_policy: draft.role.work_policy }
                    : {}),
                },
              }
            : {}),
        };
        rememberCreation(user.id, pending.current);
      }
      created = await awaitAbortable(
        createSynth(pending.current, signal),
        signal,
      );
      signal.throwIfAborted();
      clearCreation(user.id);
      pending.current = null;
      refresh();
      conversationID.current ??= api.operationID();
      const chat = await awaitAbortable(
        api.createInstanceConversation(
          created.id,
          conversationID.current,
          signal,
        ),
        signal,
      );
      signal.throwIfAborted();
      router.push(
        `/workspace/chats/${encodeURIComponent(chat.thread_id)}?welcome=1`,
      );
      onOpenChange(false);
    } catch (error) {
      if (signal.aborted) return;
      if (created) {
        router.push(`/workspace/instances?instance=${created.id}&added=1`);
        onOpenChange(false);
      } else if (error instanceof api.InstanceApiError) {
        clearCreation(user.id);
        pending.current = null;
        setFailure({ type: "refused", error });
        if (error.reason === "synth-none-free") onNoStorage?.();
        refresh();
      } else setFailure({ type: "unconfirmed" });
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
        if (!open && !busyRef.current) onOpenChange(false);
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl"
        aria-describedby={undefined}
        showCloseButton={!busy}
      >
        <DialogTitle>{t.synths.list.new}</DialogTitle>
        <BriefStep
          value={draft}
          onChange={setDraft}
          disabled={busy || failure?.type === "unconfirmed"}
        />
        <p className="text-muted-foreground text-sm">{copy.filesNote(typed)}</p>
        {busy && (
          <div role="status">
            <p>{copy.progress(name)}</p>
            {slow && <p>{t.agentInstances.create.slow}</p>}
          </div>
        )}
        {failure && (
          <CreationFailureNotice
            failure={failure}
            name={name}
            providerName={providerName}
            supportURL={supportURL}
          />
        )}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => onOpenChange(false)}
          >
            {t.common.cancel}
          </Button>
          {!(failure?.type === "refused" && isFinalRefusal(failure.error)) && (
            <Button
              type="button"
              disabled={busy || !canCreate || (!pending.current && !valid)}
              onClick={() => void submit()}
            >
              {failure ? t.agentInstances.retry : copy.submit}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
