"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ClipboardListIcon } from "lucide-react";
import Link from "next/link";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import { AssignmentForm } from "@/components/workspace/instances/work-panel";
import { synthURL } from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { conversationFile } from "@/core/agent-instances/attached-paths";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import type { AssignmentDraft } from "@/core/messages/chat-tools";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { type AgentTarget, webPageHref } from "@/core/telegram-bots/web-pages";

/** A proposal saves nothing: a person gives the assignment from it. */
export function AssignmentCard({
  draft,
  target,
  synth,
  threadId,
  confirm = false,
}: {
  draft: AssignmentDraft;
  target: AgentTarget;
  synth?: SynthDetail | null;
  threadId?: string;
  /** Whether the reader may give it here. A Telegram proposal is confirmed there. */
  confirm?: boolean;
}) {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const titleId = useId();
  const [giving, setGiving] = useState(false);
  const [given, setGiven] = useState(false);
  if (target.kind !== "agent") return null;
  const due =
    draft.due_text ??
    (draft.due_at ? new Date(draft.due_at).toLocaleString(locale) : null);
  const href = given
    ? synthURL(target.id, { tab: "work" })
    : webPageHref("work", target, "");
  const files = draft.files.flatMap((path) => {
    const file = conversationFile(path, threadId ?? "");
    return file ? [file] : [];
  });
  const offered =
    confirm &&
    !given &&
    !!synth &&
    !!threadId &&
    synth.status === "active" &&
    hasCeiling(user?.permissions, "agents:write");
  return (
    <section
      data-theme-part="card"
      aria-labelledby={titleId}
      className="border-border bg-card/70 text-card-foreground rounded-lg border p-4 shadow-xs"
      data-testid="assignment-card"
    >
      <div className="flex items-start gap-3">
        <div
          data-theme-part="tile"
          className="bg-primary/10 text-primary mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md"
        >
          <ClipboardListIcon className="size-4" />
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          <h2 id={titleId} className="text-sm leading-5 font-medium">
            {t.assignmentCard.title(target.name)}
          </h2>
          <dl className="space-y-3 text-sm">
            <div>
              <dt className="text-muted-foreground">{t.agentWork.objective}</dt>
              <dd className="wrap-anywhere whitespace-pre-wrap">
                {draft.objective}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">{t.agentWork.criteria}</dt>
              <dd className="wrap-anywhere whitespace-pre-wrap">
                {draft.success_criteria}
              </dd>
            </div>
            {due && (
              <div>
                <dt className="text-muted-foreground">
                  {t.assignmentCard.deadline}
                </dt>
                <dd className="wrap-anywhere whitespace-pre-wrap">{due}</dd>
              </div>
            )}
            {files.length > 0 && (
              <div>
                <dt className="text-muted-foreground">
                  {t.agentInstances.tabs.files}
                </dt>
                {files.map((file) => (
                  <dd key={file} className="wrap-anywhere">
                    {file}
                  </dd>
                ))}
              </div>
            )}
          </dl>
          {synth && (
            <p className="text-muted-foreground text-sm">
              {synth.sharing === "shared"
                ? t.assignmentCard.audience(target.name)
                : t.assignmentCard.audiencePrivate}
            </p>
          )}
          {offered && (
            <Button
              type="button"
              variant="outline"
              onClick={() => setGiving(true)}
            >
              {t.agentWork.delegate}
            </Button>
          )}
          {!confirm && (
            <p className="text-muted-foreground text-sm">
              {t.assignmentCard.note(target.name)}
            </p>
          )}
          {href && (
            <Link
              className="text-primary text-sm underline underline-offset-4"
              href={href}
            >
              {t.telegramBots.webPage.work}
            </Link>
          )}
        </div>
      </div>
      {giving && offered && (
        <GiveAssignment
          draft={draft}
          files={files}
          synth={synth}
          threadId={threadId}
          close={() => setGiving(false)}
          given={() => {
            setGiven(true);
            setGiving(false);
          }}
        />
      )}
    </section>
  );
}

function GiveAssignment({
  draft,
  files,
  synth,
  threadId,
  close,
  given,
}: {
  draft: AssignmentDraft;
  files: string[];
  synth: SynthDetail;
  threadId: string;
  close: () => void;
  given: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const reader = useRefusalReader(synth);
  const capture = useSpaceActionSignal(synth.id);
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // An unanswered request is repeated as it was sent, so nothing is given twice.
  const [unanswered, setUnanswered] =
    useState<Parameters<typeof api.delegateWork>[1]>();
  async function give(body: Parameters<typeof api.delegateWork>[1]) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    const signal = capture();
    try {
      await api.delegateWork(synth.id, body, signal);
      if (signal.aborted) return;
      void client.invalidateQueries({ queryKey: ["agent-work"] });
      given();
    } catch (failure) {
      if (signal.aborted) return;
      const definite =
        failure instanceof api.InstanceApiError &&
        failure.status >= 400 &&
        failure.status < 500;
      setUnanswered(definite ? undefined : body);
      setError(
        definite
          ? (synthRefusal(t, failure.reason, reader) ??
              (failure.reason === "storage-busy"
                ? t.agentInstances.filesBusy(synth.name)
                : t.agentInstances.operationError))
          : t.agentWork.unconfirmed,
      );
    } finally {
      busyRef.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent
        className="max-h-[85dvh] overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogTitle>{t.assignmentCard.title(synth.name)}</DialogTitle>
        <p className="text-sm">
          {synth.sharing === "shared"
            ? t.assignmentCard.audience(synth.name)
            : t.assignmentCard.audiencePrivate}
        </p>
        {error && <p role="alert">{error}</p>}
        {unanswered && (
          <Button disabled={busy} onClick={() => void give(unanswered)}>
            {t.agentWork.retry}
          </Button>
        )}
        <AssignmentForm
          homeId={synth.home_id}
          manager={isOwner(synth)}
          disabled={busy || !!unanswered}
          suggested={draft.objective}
          suggestedCriteria={draft.success_criteria}
          suggestedDue={draft.due_at}
          submit={(assignment) =>
            void give({
              ...assignment,
              operation_id: api.operationID(),
              ...(files.length
                ? { conversation_files: { thread_id: threadId, paths: files } }
                : {}),
            })
          }
          cancel={close}
        />
      </DialogContent>
    </Dialog>
  );
}
