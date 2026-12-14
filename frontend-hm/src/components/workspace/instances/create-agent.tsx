"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { useWorkspaceNavigationGuard } from "@/components/workspace/workspace-navigation";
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
import {
  useAgentInstances,
  useBranding,
  useDocumentTitle,
} from "@/core/features";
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
import { useSynthCreationPause } from "./synth-creation-pause";

const synthListPath = "/workspace/synths";

export function CreateSynthPage() {
  const { user } = useAuth();
  const { t } = useI18n();
  const feature = useAgentInstances();
  const router = useRouter();
  const { noRoom } = useSynthCreationPause();
  const [admitted, setAdmitted] = useState(false);
  useDocumentTitle(t.synths.list.new, t.pages.appName);
  const { allowed, inUse, perUser, mine } = feature.synths;
  const permitted =
    !!user &&
    hasCeiling(user.permissions, "agents:read") &&
    hasCeiling(user.permissions, "agents:write");
  const available =
    feature.known &&
    feature.enabled &&
    feature.execution === "ready" &&
    allowed > inUse &&
    perUser > mine &&
    !noRoom;
  useEffect(() => {
    if (admitted || feature.isLoading) return;
    if (permitted && available) setAdmitted(true);
    else router.replace(synthListPath);
  }, [admitted, available, feature.isLoading, permitted, router]);
  if (!admitted || !permitted) return null;
  return (
    <CreateSynthForm
      key={`${user.id}:${user.system_role}:${user.permissions?.join(",")}`}
    />
  );
}

function CreateSynthForm() {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.create;
  const { providerName, supportURL } = useBranding();
  const { markNoRoom } = useSynthCreationPause();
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
  const [submitted, setSubmitted] = useState(false);
  const [sentName, setSentName] = useState("");
  const [leaving, setLeaving] = useState<string | null>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const firstChoice = useRef<HTMLInputElement>(null);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  const refusal = useRef<HTMLDivElement>(null);
  const leaveOpener = useRef<HTMLElement>(null);
  const keepEditing = useRef<HTMLButtonElement>(null);
  const progressId = useId();
  const guard = useWorkspaceNavigationGuard();
  const typed = draft.name.trim();
  const dirty =
    draft.name.length > 0 || draft.sharing !== null || draft.brief.length > 0;
  const refused = failure?.type === "refused" && isFinalRefusal(failure.error);
  const interceptLeave = useCallback(
    (destination: string, opener: HTMLElement) => {
      if (busyRef.current || !dirty) return false;
      leaveOpener.current = opener;
      setLeaving(destination);
      return true;
    },
    [dirty],
  );

  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(() => {
    if (!guard) return;
    guard.current = interceptLeave;
    return () => {
      if (guard.current === interceptLeave) guard.current = null;
    };
  }, [guard, interceptLeave]);
  useLayoutEffect(() => {
    if (refused) refusal.current?.focus({ preventScroll: true });
  }, [refused]);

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
    if (busyRef.current || !user || refused) return;
    if (!pending.current) {
      setSubmitted(true);
      const invalidField =
        !typed || Array.from(typed).length > 128
          ? nameField
          : !draft.sharing
            ? firstChoice
            : Array.from(draft.brief).length > MAX_BRIEF
              ? briefField
              : null;
      if (invalidField) {
        invalidField.current?.focus();
        return;
      }
    }
    submitButton.current?.focus({ preventScroll: true });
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
        setSentName(pending.current.name);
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
      router.replace(
        `/workspace/chats/${encodeURIComponent(chat.thread_id)}?welcome=1`,
      );
    } catch (error) {
      if (signal.aborted) return;
      if (created) {
        router.replace(`/workspace/instances?instance=${created.id}&added=1`);
      } else if (error instanceof api.InstanceApiError) {
        clearCreation(user.id);
        pending.current = null;
        setFailure({ type: "refused", error });
        if (error.reason === "synth-none-free") markNoRoom();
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
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader
        className="h-14"
        backLink={
          <Button asChild variant="ghost">
            <Link
              href={synthListPath}
              onClick={(event) => {
                if (
                  event.metaKey ||
                  event.ctrlKey ||
                  event.shiftKey ||
                  event.altKey
                )
                  return;
                if (interceptLeave(synthListPath, event.currentTarget))
                  event.preventDefault();
              }}
            >
              <ChevronLeft aria-hidden />
              {t.synths.list.title}
            </Link>
          </Button>
        }
      />
      <WorkspaceBody>
        <div className="h-full w-full overflow-y-auto">
          <div className="mx-auto w-full max-w-[720px] space-y-5 px-4 pt-4 pb-8 sm:p-6 sm:pb-10">
            <div className="space-y-2">
              <h1
                ref={heading}
                tabIndex={-1}
                className="w-fit rounded-sm text-[22px] leading-7 font-semibold"
              >
                {t.synths.list.new}
              </h1>
              <p className="text-muted-foreground text-[13px] leading-5">
                {copy.introduction}
              </p>
            </div>
            <form
              className="space-y-5"
              noValidate
              onSubmit={(event) => {
                event.preventDefault();
                void submit();
              }}
            >
              <BriefStep
                value={draft}
                onChange={setDraft}
                disabled={busy || failure?.type === "unconfirmed"}
                submitted={submitted}
                nameField={nameField}
                firstChoice={firstChoice}
                briefField={briefField}
              />
              <p className="text-muted-foreground text-[13px] leading-5">
                {copy.filesNote}
              </p>
              {busy && (
                <div
                  id={progressId}
                  className="text-muted-foreground flex items-center gap-2 text-[13px] leading-5 wrap-anywhere"
                  role="status"
                >
                  <span
                    className="bg-primary size-2 shrink-0 rounded-full"
                    aria-hidden
                  />
                  <p className="min-w-0">
                    {copy.progress(sentName)}
                    {slow && <> {t.agentInstances.create.slow}</>}
                  </p>
                </div>
              )}
              {failure && (
                <CreationFailureNotice
                  failure={failure}
                  name={sentName}
                  providerName={
                    user?.system_role === "admin" ? providerName : null
                  }
                  supportURL={user?.system_role === "admin" ? supportURL : null}
                  pageNotice={refusal}
                />
              )}
              <div className="grid auto-cols-fr grid-flow-col gap-2 pt-2 sm:flex sm:flex-wrap">
                <Button
                  type="button"
                  variant="outline"
                  aria-disabled={busy || undefined}
                  aria-describedby={busy ? progressId : undefined}
                  className="aria-disabled:opacity-50"
                  onClick={(event) => {
                    if (busyRef.current) return;
                    if (!interceptLeave(synthListPath, event.currentTarget))
                      router.push(synthListPath);
                  }}
                >
                  {t.common.cancel}
                </Button>
                {!refused && (
                  <Button
                    ref={submitButton}
                    type="submit"
                    aria-disabled={busy || undefined}
                    aria-describedby={busy ? progressId : undefined}
                    className="aria-disabled:opacity-50"
                  >
                    {failure ? t.agentInstances.retry : copy.submit}
                  </Button>
                )}
              </div>
            </form>
          </div>
        </div>
      </WorkspaceBody>
      <Dialog
        open={leaving !== null}
        onOpenChange={(open) => {
          if (!open) setLeaving(null);
        }}
      >
        <DialogContent
          returnFocus={leaveOpener}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            keepEditing.current?.focus({ preventScroll: true });
          }}
        >
          <DialogHeader className="border-b pb-3">
            <DialogTitle>{copy.leaveTitle}</DialogTitle>
          </DialogHeader>
          <DialogDescription>{copy.leaveHelp}</DialogDescription>
          <DialogFooter className="grid grid-cols-2 border-t pt-3 md:flex">
            <Button
              ref={keepEditing}
              type="button"
              variant="outline"
              onClick={() => setLeaving(null)}
            >
              {copy.keepEditing}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                if (!leaving) return;
                const replace = takeWorkspaceDialogDepth() > 0;
                setLeaving(null);
                if (replace) router.replace(leaving);
                else router.push(leaving);
              }}
            >
              {copy.leave}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </WorkspaceContainer>
  );
}
