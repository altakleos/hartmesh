"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { withSentence } from "@/core/agent-instances/added-sentence";
import { synthURL } from "@/core/agent-instances/addresses";
import { mayCopy, suggestedName } from "@/core/agent-instances/copies";
import { keptSynthKey } from "@/core/agent-instances/kept-synth";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  getSynth,
  getSynthDefinition,
  type SynthDetail,
} from "@/core/agent-instances/synths";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useDocumentTitle } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import { AddedSentence } from "./added-sentence";
import { MAX_BRIEF } from "./brief-step";
import type { CreationFailure } from "./creation-failure";
import {
  CreationForm,
  CreationFrame,
  fitsAsName,
  SynthNameField,
} from "./creation-form";
import { CreationBackLink, useLeaveCreation } from "./leave-creation";
import { SynthInstructions } from "./synth-instructions";
import { useKeptSynth } from "./use-kept-synth";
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
    <CreationFrame back={<BackToSynth id={id} />}>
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
    </CreationFrame>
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
  const { t, locale } = useI18n();
  const { copy } = useSynthStartCopy();
  const router = useRouter();
  const [suggested] = useState(() => ({
    name: suggestedName(synth.name, copy.named),
    brief: withSentence(original, locale),
  }));
  const { user } = useAuth();
  const { kept, keep, drop } = useKeptSynth<{
    name: string;
    brief: string;
    source: string;
  }>(keptSynthKey(user?.id ?? "", `copy:${synth.id}`));
  // Changed instructions come back with the source they were made from.
  // Unchanged ones give way to what the source says now.
  const [changed] = useState(() =>
    kept?.brief !== undefined &&
    kept.source !== undefined &&
    kept.brief !== withSentence(kept.source, locale)
      ? { brief: kept.brief, source: kept.source }
      : undefined,
  );
  const madeFrom = changed?.source ?? original;
  const [name, setName] = useState(kept?.name ?? suggested.name);
  const [brief, setBrief] = useState(changed?.brief ?? suggested.brief);
  const [submitted, setSubmitted] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  useDocumentTitle(copy.title(synth.name), t.pages.appName);

  function request() {
    setSubmitted(true);
    const invalidField =
      Array.from(brief).length > MAX_BRIEF
        ? briefField
        : !fitsAsName(name)
          ? nameField
          : null;
    if (invalidField) {
      invalidField.current?.focus();
      return null;
    }
    return {
      name: name.trim(),
      sharing: "shared" as const,
      brief,
      copy_of: synth.id,
    };
  }
  const creation = useSynthCreation({
    request,
    submitButton,
    onCreated: drop,
  });
  const dirty = name !== suggested.name || brief !== suggested.brief;
  const { intercept, question } = useLeaveCreation(
    dirty,
    creation.busyRef,
    drop,
  );
  useEffect(() => {
    keep(dirty ? { name, brief, source: madeFrom } : undefined);
  }, [brief, dirty, keep, madeFrom, name]);
  const disabled = creation.busy || creation.failure?.type === "unconfirmed";

  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);

  return (
    <CreationFrame back={<BackToSynth id={synth.id} intercept={intercept} />}>
      <CreationForm
        creation={creation}
        submitButton={submitButton}
        because={reasonOf}
        onCancel={(opener) => {
          if (!intercept(synthURL(synth.id), opener))
            router.push(synthURL(synth.id));
        }}
      >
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
        <AddedSentence value={brief} onChange={setBrief} disabled={disabled} />
        <SynthNameField
          value={name}
          onChange={setName}
          field={nameField}
          submitted={submitted}
          disabled={disabled}
        />
        <WhatItCannotSee needs={synth.job?.needs ?? []} />
      </CreationForm>
      {question}
    </CreationFrame>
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
