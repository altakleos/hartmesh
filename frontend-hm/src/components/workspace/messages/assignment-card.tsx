"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ClipboardListIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useRef, useState, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { useRefusalReader } from "@/components/workspace/instances/refusal-reader";
import { AssignmentForm } from "@/components/workspace/instances/work-panel";
import { TaskForm } from "@/components/workspace/tasks/task-form";
import { synthURL } from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { conversationFile } from "@/core/agent-instances/attached-paths";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { synthRefusal } from "@/core/agent-instances/refusals";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSynthTasks } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import type { AssignmentDraft } from "@/core/messages/chat-tools";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { withDeadline } from "@/core/synth-tasks/form";
import { addressOf } from "@/core/synth-tasks/given";
import { type AgentTarget, webPageHref } from "@/core/telegram-bots/web-pages";

const dueOf = (draft: AssignmentDraft, locale: string) =>
  draft.due_text ??
  (draft.due_at ? new Date(draft.due_at).toLocaleString(locale) : null);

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
  const opener = useRef<HTMLButtonElement>(null);
  /** Where what was given is found. */
  const [given, setGiven] = useState<string>();
  if (target.kind !== "agent") return null;
  const due = dueOf(draft, locale);
  const href = given ?? webPageHref("work", target, "");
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
            <Audience shared={synth.sharing === "shared"} name={target.name} />
          )}
          {offered && (
            <Button
              ref={opener}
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
        <Give
          draft={draft}
          files={files}
          synth={synth}
          threadId={threadId}
          opener={opener}
          close={() => setGiving(false)}
          given={(address) => {
            setGiven(address);
            setGiving(false);
          }}
        />
      )}
    </section>
  );
}

function Audience({ shared, name }: { shared: boolean; name: string }) {
  const { t } = useI18n();
  // Where the form asks who can open the task, the card promises nothing.
  const chosenInForm = useSynthTasks();
  return (
    <p className="text-muted-foreground text-sm">
      {shared && !chosenInForm
        ? t.assignmentCard.audience(name)
        : t.assignmentCard.audiencePrivate}
    </p>
  );
}

interface GiveProps {
  draft: AssignmentDraft;
  files: string[];
  synth: SynthDetail;
  threadId: string;
  opener: RefObject<HTMLButtonElement | null>;
  close: () => void;
  /** With the address where it is found from now on. */
  given: (address: string) => void;
}

function Give(props: GiveProps) {
  return useSynthTasks() ? (
    <GiveTask {...props} />
  ) : (
    <GiveAssignment {...props} />
  );
}

/** The one form for every task, in a window over the conversation. */
function GiveTask({
  draft,
  files,
  synth,
  threadId,
  opener,
  close,
  given,
}: GiveProps) {
  const { locale } = useI18n();
  const router = useRouter();
  const back = useRef<((action?: () => void) => void) | null>(null);
  const words = withDeadline(
    draft.objective,
    dueOf(draft, locale),
    taskFormTranslations(locale).deadline,
  );
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        // It asks first when something was typed, and stays while it does.
        if (!open) (back.current ?? close)();
      }}
    >
      <DialogContent
        showCloseButton={false}
        returnFocus={opener}
        className="max-h-[85dvh] overflow-y-auto p-0 md:p-0"
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => event.preventDefault()}
      >
        <TaskForm
          windowed
          synth={synth}
          start={{
            who: synth.id,
            when: "now",
            words,
            done: draft.success_criteria,
            // They came out of this conversation, so they are as old as it.
            from: {
              source: { thread_id: threadId },
              words,
              done: draft.success_criteria,
            },
            beside: {
              [synth.id]: files.length
                ? { copied: { thread_id: threadId, paths: files } }
                : {},
            },
          }}
          cancel={close}
          backRef={back}
          onGiven={(made) => {
            const address = addressOf(made);
            // Its page says why it was not started. The window first takes its
            // own step in the history back, which would undo the way there.
            if (made.kind === "start" && made.refused)
              closeWorkspaceDialogThen(
                () => given(address),
                () => router.push(address),
              );
            else given(address);
          }}
        />
      </DialogContent>
    </Dialog>
  );
}

function GiveAssignment({
  draft,
  files,
  synth,
  threadId,
  close,
  given,
}: GiveProps) {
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
      given(synthURL(synth.id, { tab: "work" }));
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
              words_from: {
                thread_id: threadId,
                unaltered: [
                  ...(assignment.objective === draft.objective.trim()
                    ? ["words" as const]
                    : []),
                  ...(assignment.success_criteria ===
                  draft.success_criteria.trim()
                    ? ["done" as const]
                    : []),
                ],
              },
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
