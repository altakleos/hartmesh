"use client";

import { useRouter } from "next/navigation";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBranding,
  useDocumentTitle,
} from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import {
  BriefStep,
  EMPTY_DRAFT,
  MAX_BRIEF,
  type BriefDraft,
} from "./brief-step";
import { CreationFailureNotice, isFinalRefusal } from "./creation-failure";
import {
  CreationBackLink,
  CreationProgress,
  useLeaveCreation,
} from "./leave-creation";
import { NewSynth } from "./new-synth";
import { useSynthCreationPause } from "./synth-creation-pause";
import { useSynthCreation } from "./use-synth-creation";

const synthListPath = "/workspace/synths";

export function CreateSynthPage() {
  const { user } = useAuth();
  const { t } = useI18n();
  const feature = useAgentInstances();
  const router = useRouter();
  const { noRoom } = useSynthCreationPause();
  // Decided once: what is typed must not go when the features are read again.
  const [admitted, setAdmitted] = useState<"job" | "form">();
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
    if (permitted && available) setAdmitted(feature.start ? "job" : "form");
    else router.replace(synthListPath);
  }, [
    admitted,
    available,
    feature.isLoading,
    feature.start,
    permitted,
    router,
  ]);
  if (!admitted || !permitted) return null;
  const account = `${user.id}:${user.system_role}:${user.permissions?.join(",")}`;
  return admitted === "job" ? (
    <NewSynth key={account} />
  ) : (
    <CreateSynthForm key={account} />
  );
}

function CreateSynthForm() {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.synths.create;
  const { providerName, supportURL } = useBranding();
  const router = useRouter();
  const [draft, setDraft] = useState<BriefDraft>(EMPTY_DRAFT);
  const [submitted, setSubmitted] = useState(false);
  const nameField = useRef<HTMLInputElement>(null);
  const firstChoice = useRef<HTMLInputElement>(null);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  const refusal = useRef<HTMLDivElement>(null);
  const progressId = useId();
  const typed = draft.name.trim();
  const dirty =
    draft.name.length > 0 || draft.sharing !== null || draft.brief.length > 0;

  function request() {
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
      return null;
    }
    return {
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
  }
  const { submit, busy, busyRef, slow, failure, sentName } = useSynthCreation({
    request,
    submitButton,
  });
  const { intercept, question } = useLeaveCreation(dirty, busyRef);
  const refused = failure?.type === "refused" && isFinalRefusal(failure.error);

  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(() => {
    if (refused) refusal.current?.focus({ preventScroll: true });
  }, [refused]);

  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader
        className="h-14"
        backLink={
          <CreationBackLink
            href={synthListPath}
            label={t.synths.list.title}
            intercept={intercept}
          />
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
                if (!refused) void submit();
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
                <CreationProgress id={progressId} name={sentName} slow={slow} />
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
                    if (!intercept(synthListPath, event.currentTarget))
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
      {question}
    </WorkspaceContainer>
  );
}
