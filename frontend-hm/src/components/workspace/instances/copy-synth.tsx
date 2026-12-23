"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { withSentence } from "@/core/agent-instances/added-sentence";
import { synthURL } from "@/core/agent-instances/addresses";
import { mayCopy, suggestedName } from "@/core/agent-instances/copies";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  getSynth,
  getSynthDefinition,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBranding,
  useDocumentTitle,
} from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import { AddedSentence } from "./added-sentence";
import { FieldError, MAX_BRIEF } from "./brief-step";
import {
  CreationFailureNotice,
  isFinalRefusal,
  type CreationFailure,
} from "./creation-failure";
import {
  CreationBackLink,
  CreationProgress,
  useLeaveCreation,
} from "./leave-creation";
import { SynthInstructions } from "./synth-instructions";
import { useSynthCreation } from "./use-synth-creation";
import { useSynthStartCopy } from "./use-synth-start-copy";
import { WhatItCannotSee } from "./what-it-cannot-see";

/** Makes a shared copy of the person's own private synth. */
export function CopySynthPage() {
  const { user } = useAuth();
  const feature = useAgentInstances();
  const router = useRouter();
  const requested = useSearchParams().get("instance") ?? "";
  const [admitted, setAdmitted] = useState(false);
  const permitted =
    !!user &&
    hasCeiling(user.permissions, "agents:read") &&
    hasCeiling(user.permissions, "agents:write") &&
    /^[0-9a-f]{32}$/.test(requested);
  useEffect(() => {
    if (admitted || feature.isLoading) return;
    if (permitted && feature.known && feature.start) setAdmitted(true);
    else router.replace("/workspace/synths");
  }, [
    admitted,
    feature.isLoading,
    feature.known,
    feature.start,
    permitted,
    router,
  ]);
  if (!admitted || !permitted) return null;
  return (
    <CopySource
      key={`${user.id}:${user.system_role}:${user.permissions?.join(",")}:${requested}`}
      id={requested}
      reader={user.id}
    />
  );
}

function CopySource({ id, reader }: { id: string; reader: string }) {
  const { t } = useI18n();
  const router = useRouter();
  const back = synthURL(id);
  // Read once: what the person changed here must not give way to a later read.
  const source = useQuery({
    queryKey: ["synth-copy-source", reader, id],
    queryFn: async ({ signal }) => {
      const synth = await readAccessible(getSynth(id, signal));
      if (!synth || !mayCopy(synth)) return null;
      const definition = await getSynthDefinition(id, signal);
      return { synth, brief: definition.brief };
    },
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const nothing = source.data === null;
  useEffect(() => {
    if (nothing) router.replace(back);
  }, [back, nothing, router]);
  if (source.data)
    return (
      <CopySynthForm synth={source.data.synth} brief={source.data.brief} />
    );
  return (
    <CopyFrame back={<BackToSynth id={id} />}>
      <div className="w-full max-w-[720px] space-y-3 px-4 pt-4 sm:p-6">
        {source.isError && !source.isFetching ? (
          <div className="space-y-3" role="alert">
            <p>{t.agentInstances.operationError}</p>
            <Button
              type="button"
              variant="outline"
              onClick={() => void source.refetch()}
            >
              {t.agentInstances.refresh}
            </Button>
          </div>
        ) : (
          <p role="status">{t.agentInstances.loading}</p>
        )}
      </div>
    </CopyFrame>
  );
}

function CopyFrame({
  back,
  children,
}: {
  back: ReactNode;
  children: ReactNode;
}) {
  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader className="h-14" backLink={back} />
      <WorkspaceBody>{children}</WorkspaceBody>
    </WorkspaceContainer>
  );
}

function BackToSynth({
  id,
  intercept,
}: {
  id: string;
  intercept?: (destination: string, opener: HTMLElement) => boolean;
}) {
  return (
    <CreationBackLink
      href={synthURL(id)}
      label={useSynthStartCopy().synth}
      intercept={intercept}
    />
  );
}

function CopySynthForm({
  synth,
  brief: original,
}: {
  synth: SynthDetail;
  brief: string;
}) {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const start = useSynthStartCopy();
  const copy = start.copy;
  const branding = useBranding();
  const router = useRouter();
  const [suggested] = useState(() => ({
    name: suggestedName(synth.name, copy.named),
    brief: withSentence(original, locale),
  }));
  const [name, setName] = useState(suggested.name);
  const [brief, setBrief] = useState(suggested.brief);
  const [submitted, setSubmitted] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  const outcome = useRef<HTMLDivElement>(null);
  const refusal = useRef<HTMLDivElement>(null);
  const id = useId();
  const typed = name.trim();
  const nameError =
    Array.from(typed).length > 128
      ? t.agentInstances.create.nameInvalid
      : submitted && !typed
        ? t.synths.create.nameRequired
        : null;
  useDocumentTitle(copy.title(synth.name), t.pages.appName);

  function request() {
    setSubmitted(true);
    const invalidField =
      Array.from(brief).length > MAX_BRIEF
        ? briefField
        : !typed || Array.from(typed).length > 128
          ? nameField
          : null;
    if (invalidField) {
      invalidField.current?.focus();
      return null;
    }
    return {
      name: typed,
      sharing: "shared" as const,
      brief,
      copy_of: synth.id,
    };
  }
  const { submit, busy, busyRef, slow, failure, sentName } = useSynthCreation({
    request,
    submitButton,
  });
  const { intercept, question } = useLeaveCreation(
    name !== suggested.name || brief !== suggested.brief,
    busyRef,
  );
  const unconfirmed = failure?.type === "unconfirmed";
  const disabled = busy || unconfirmed;
  const administrator = user?.system_role === "admin";
  const progressId = `${id}-progress`;

  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(() => {
    if (busy || failure)
      outcome.current?.scrollIntoView?.({ block: "nearest" });
    if (failure?.type === "refused" && isFinalRefusal(failure.error))
      refusal.current?.focus({ preventScroll: true });
  }, [busy, failure]);

  return (
    <CopyFrame back={<BackToSynth id={synth.id} intercept={intercept} />}>
      <form
        className="flex h-full min-h-0 w-full flex-col"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="min-h-0 w-full flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-[720px] space-y-5 px-4 pt-4 pb-6 sm:p-6">
            <h1
              ref={heading}
              tabIndex={-1}
              className="w-fit max-w-full rounded-sm text-[22px] leading-7 font-semibold wrap-anywhere"
            >
              {copy.title(synth.name)}
            </h1>
            <div className="bg-muted space-y-1 rounded-xl p-3.5 wrap-anywhere">
              <p>{copy.who}</p>
              <p className="text-muted-foreground text-[13px] leading-5">
                {copy.what(synth.name)}
              </p>
            </div>
            <SynthInstructions
              value={brief}
              onChange={setBrief}
              help={copy.readable}
              field={briefField}
              disabled={disabled}
            />
            <AddedSentence
              value={brief}
              onChange={setBrief}
              disabled={disabled}
            />
            <div className="space-y-2">
              <label className="block font-semibold" htmlFor={`${id}-name`}>
                {t.synths.create.name}
              </label>
              <Input
                ref={nameField}
                id={`${id}-name`}
                className="control-target h-11 disabled:opacity-100"
                value={name}
                disabled={disabled}
                aria-describedby={nameError ? `${id}-name-error` : undefined}
                aria-invalid={!!nameError}
                onChange={(event) => setName(event.target.value)}
              />
              {nameError && (
                <FieldError id={`${id}-name-error`}>{nameError}</FieldError>
              )}
            </div>
            <WhatItCannotSee needs={synth.job?.needs ?? []} />
            <div ref={outcome}>
              {busy && (
                <CreationProgress id={progressId} name={sentName} slow={slow} />
              )}
              {failure && (
                <CreationFailureNotice
                  failure={failure}
                  name={sentName}
                  providerName={administrator ? branding.providerName : null}
                  supportURL={administrator ? branding.supportURL : null}
                  pageNotice={refusal}
                  because={reasonOf(failure)}
                  kept={start.keptOpen}
                />
              )}
            </div>
          </div>
        </div>
        <div className="w-full shrink-0 border-t">
          <div className="grid auto-cols-fr grid-flow-col gap-2 px-4 py-2.5 sm:flex sm:justify-end sm:px-6">
            <Button
              type="button"
              variant="outline"
              className="h-auto min-w-0 whitespace-normal aria-disabled:opacity-50"
              aria-disabled={busy || undefined}
              aria-describedby={busy ? progressId : undefined}
              onClick={(event) => {
                if (busyRef.current) return;
                if (!intercept(synthURL(synth.id), event.currentTarget))
                  router.push(synthURL(synth.id));
              }}
            >
              {t.common.cancel}
            </Button>
            {/* A refusal does not last: a place may be free by the next press. */}
            <Button
              ref={submitButton}
              type="submit"
              className="h-auto min-w-0 whitespace-normal aria-disabled:opacity-50"
              aria-disabled={busy || undefined}
              aria-describedby={busy ? progressId : undefined}
            >
              {unconfirmed ? t.agentInstances.retry : t.synths.create.submit}
            </Button>
          </div>
        </div>
      </form>
      {question}
    </CopyFrame>
  );

  /** What stands in the way at the synth that is copied; null for every other refusal. */
  function reasonOf({ error }: CreationFailure) {
    const refusals = t.synths.refusals;
    if (error?.reason === "lifecycle-pending")
      return refusals["lifecycle-pending"].owner(synth.name);
    if (error?.reason === "not-private") return copy.onlyPrivate;
    if (error?.reason === "not-owner" || error?.status === 404)
      return refusals.unavailable;
    return null;
  }
}
