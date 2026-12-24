"use client";

import { useQuery } from "@tanstack/react-query";
import { Bot, ChevronRight } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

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
import { SERVICE_GLYPHS } from "@/components/workspace/connections/parts";
import {
  begin,
  chooseSharing,
  hasNewText,
  hasOwnWords,
  inLocale,
  isDirty,
  keepOwn,
  NEW_SYNTH,
  readAnew,
  replacesOwn,
  typeName,
} from "@/core/agent-instances/new-synth";
import { listSynthJobs, type SynthJob } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { valueIn } from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";

import { AddedSentence } from "./added-sentence";
import { MAX_BRIEF } from "./brief-step";
import {
  CreationForm,
  CreationFrame,
  fitsAsName,
  SynthNameField,
} from "./creation-form";
import { CreationBackLink, useLeaveCreation } from "./leave-creation";
import { SynthInstructions } from "./synth-instructions";
import { useSynthCreation } from "./use-synth-creation";
import { useSynthStartCopy } from "./use-synth-start-copy";
import { WhatItCannotSee } from "./what-it-cannot-see";
import { WhoWillUseIt } from "./who-will-use-it";

const LIST = "/workspace/synths";
const FIRST_STEP = `${LIST}/new`;
const SECOND_STEP = `${FIRST_STEP}?step=instructions`;

/** Makes a synth: first what it should do, then everything that follows from it, to read and change. */
export function NewSynth() {
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const start = useSynthStartCopy();
  const id = useId();
  const router = useRouter();
  const atSecond = useSearchParams().get("step") === "instructions";
  const [synth, setSynth] = useState(NEW_SYNTH);
  const [replacement, setReplacement] = useState<SynthJob | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const opener = useRef<HTMLElement>(null);
  const keepMine = useRef<HTMLButtonElement>(null);
  const goesOn = useRef(false);
  const goesBack = useRef(false);
  const [recovered, setRecovered] = useState(0);
  const nameField = useRef<HTMLInputElement>(null);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  // Read once: a row must not change while somebody reads it.
  const jobs = useQuery({
    queryKey: ["synth-jobs", user?.id, user?.system_role, user?.permissions],
    queryFn: ({ signal }) => listSynthJobs(signal),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  function request() {
    setSubmitted(true);
    const invalidField =
      Array.from(synth.brief).length > MAX_BRIEF
        ? briefField
        : !fitsAsName(synth.name)
          ? nameField
          : null;
    if (invalidField) {
      invalidField.current?.focus();
      return null;
    }
    return {
      name: synth.name.trim(),
      sharing: synth.sharing,
      brief: synth.brief,
      ...(synth.job
        ? { job: { id: synth.job.id, digest: synth.job.digest } }
        : {}),
    };
  }
  const creation = useSynthCreation({ request, submitButton });
  const { failure, forget } = creation;
  const { intercept, question } = useLeaveCreation(
    isDirty(synth),
    creation.busyRef,
  );

  const nothingToChoose = jobs.data?.jobs.length === 0;
  const locked = creation.busy || failure?.type === "unconfirmed";
  const second = locked || nothingToChoose || (atSecond && synth.begun);

  // The address outlives what was typed, for example when the page is loaded again.
  useEffect(() => {
    if (atSecond && !synth.begun && !nothingToChoose)
      router.replace(FIRST_STEP);
  }, [atSecond, nothingToChoose, router, synth.begun]);
  // Back in the browser must not hide what became of a press.
  useEffect(() => {
    if (locked && !atSecond && !nothingToChoose) router.push(SECOND_STEP);
  }, [atSecond, locked, nothingToChoose, router]);
  useEffect(() => {
    if (!second) forget();
  }, [forget, second]);

  const { refetch } = jobs;
  const jobChanged = failure?.error?.reason === "job-changed";
  useEffect(() => {
    if (!jobChanged) return;
    void refetch().then(({ data }) => {
      if (data) setSynth((now) => readAnew(now, data.jobs, locale));
    });
  }, [failure, jobChanged, locale, refetch]);

  useEffect(() => {
    goesBack.current = false;
  }, [atSecond]);
  /** The page moves some time after the press: a second press must not leave it. */
  function stepBack() {
    if (goesBack.current) return;
    goesBack.current = true;
    router.back();
  }
  async function readAgain() {
    if (jobs.isFetching) return;
    const { data } = await refetch();
    if (data) setRecovered((times) => times + 1);
  }
  function goOn() {
    if (takeWorkspaceDialogDepth() > 0) router.replace(SECOND_STEP);
    else router.push(SECOND_STEP);
  }
  function choose(job: SynthJob | null, row: HTMLElement) {
    if (job && replacesOwn(synth, job)) {
      opener.current = row;
      goesOn.current = false;
      setReplacement(job);
      return;
    }
    setSynth(begin(synth, job, locale));
    goOn();
  }
  function answer(replace: boolean) {
    if (!replacement) return;
    setSynth(
      replace ? begin(synth, replacement, locale) : keepOwn(synth, replacement),
    );
    goesOn.current = true;
    goOn();
    setReplacement(null);
  }

  const back =
    second && !nothingToChoose && !locked ? (
      <CreationBackLink
        href={FIRST_STEP}
        label={start.purpose}
        intercept={() => {
          stepBack();
          return true;
        }}
      />
    ) : (
      <CreationBackLink
        href={LIST}
        label={t.synths.list.title}
        intercept={intercept}
      />
    );

  return (
    <CreationFrame back={back}>
      {!second ? (
        <div className="h-full w-full overflow-y-auto">
          <div className="mx-auto w-full max-w-[720px] space-y-5 px-4 pt-4 pb-8 sm:p-6 sm:pb-10">
            <div className="space-y-1">
              <StepHeading key={recovered} />
              <p className="text-muted-foreground text-[13px] leading-5">
                {t.synths.begin.introduction}
              </p>
            </div>
            {jobs.data ? (
              <JobRows jobs={jobs.data.jobs} onChoose={choose} />
            ) : jobs.errorUpdateCount > 0 ? (
              <div className="space-y-3" role="alert">
                <p>
                  {jobs.isFetching
                    ? t.agentInstances.loading
                    : t.agentInstances.operationError}
                </p>
                <Button
                  type="button"
                  variant="outline"
                  aria-disabled={jobs.isFetching || undefined}
                  className="aria-disabled:opacity-50"
                  onClick={() => void readAgain()}
                >
                  {t.agentInstances.retry}
                </Button>
              </div>
            ) : (
              <p role="status">{t.agentInstances.loading}</p>
            )}
            <Button
              type="button"
              variant="link"
              className="h-auto min-h-(--control-target-size) max-w-full justify-start px-0 text-left whitespace-normal underline"
              onClick={(event) => choose(null, event.currentTarget)}
            >
              {start.byHand}
            </Button>
          </div>
        </div>
      ) : (
        <CreationForm
          creation={creation}
          submitButton={submitButton}
          because={({ error }) =>
            error?.reason === "job-changed" ? start.jobChanged : null
          }
          explained={
            jobChanged &&
            synth.job &&
            hasNewText(synth) && (
              <section
                aria-labelledby={`${id}-new`}
                className="border-primary space-y-1 border-l-2 pl-3 text-sm wrap-anywhere"
              >
                <h2 id={`${id}-new`} className="font-semibold">
                  {inLocale(synth.job.title, locale)}
                </h2>
                <p className="whitespace-pre-line">
                  {inLocale(synth.job.instructions, locale)}
                </p>
              </section>
            )
          }
          onCancel={(pressed) => {
            if (!intercept(LIST, pressed)) router.push(LIST);
          }}
        >
          <StepHeading />
          {!nothingToChoose && (
            <div className="bg-muted flex min-w-0 flex-wrap items-center justify-between gap-x-3 rounded-xl px-3.5 py-2.5">
              <div className="min-w-0 flex-1 basis-40 wrap-anywhere">
                <p className="text-muted-foreground text-[13px] leading-5">
                  {start.purpose}
                </p>
                <p>
                  {synth.job
                    ? inLocale(synth.job.title, locale)
                    : start.ownInstructions}
                </p>
              </div>
              {!locked && (
                <Button
                  type="button"
                  variant="link"
                  className="h-auto min-h-(--control-target-size) shrink-0 px-0 underline"
                  onClick={stepBack}
                >
                  {start.change}
                </Button>
              )}
            </div>
          )}
          <SynthInstructions
            value={synth.brief}
            onChange={(brief) => setSynth({ ...synth, brief })}
            help={synth.job ? start.fromJob : start.inOwnWords}
            placeholder={
              synth.job ? undefined : t.agentInstances.create.briefPlaceholder
            }
            open={!synth.job || hasOwnWords(synth)}
            field={briefField}
            disabled={locked}
          />
          <SynthNameField
            value={synth.name}
            onChange={(name) => setSynth(typeName(synth, name))}
            field={nameField}
            submitted={submitted}
            placeholder={start.namePlaceholder}
            disabled={locked}
          />
          <WhoWillUseIt
            value={synth.sharing}
            onChange={(sharing) =>
              setSynth(chooseSharing(synth, sharing, locale))
            }
            disabled={locked}
          />
          {synth.sharing === "shared" && (
            <AddedSentence
              value={synth.brief}
              onChange={(brief) => setSynth({ ...synth, brief })}
              disabled={locked}
            />
          )}
          <WhatItCannotSee needs={synth.job?.needs ?? []} />
        </CreationForm>
      )}
      {question}
      <Dialog
        open={replacement !== null}
        onOpenChange={(open) => {
          if (!open) setReplacement(null);
        }}
      >
        <DialogContent
          returnFocus={opener}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            keepMine.current?.focus({ preventScroll: true });
          }}
          onCloseAutoFocus={(event) => {
            if (goesOn.current) event.preventDefault();
          }}
        >
          <DialogHeader className="border-b pb-3">
            <DialogTitle className="wrap-anywhere">
              {start.replace.title}
            </DialogTitle>
          </DialogHeader>
          <DialogDescription>{start.replace.help}</DialogDescription>
          <DialogFooter className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] border-t pt-3 md:flex [&>button]:h-auto [&>button]:whitespace-normal">
            <Button
              ref={keepMine}
              type="button"
              variant="outline"
              onClick={() => answer(false)}
            >
              {start.replace.keep}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => answer(true)}
            >
              {start.replace.replace}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </CreationFrame>
  );
}

/** Takes the focus with each step, so that a screen reader begins at its top. */
function StepHeading() {
  const { t } = useI18n();
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <h1
      ref={heading}
      tabIndex={-1}
      className="w-fit rounded-sm text-[22px] leading-7 font-semibold"
    >
      {t.synths.list.new}
    </h1>
  );
}

function JobRows({
  jobs,
  onChoose,
}: {
  jobs: SynthJob[];
  onChoose: (job: SynthJob, row: HTMLElement) => void;
}) {
  const { locale } = useI18n();
  const start = useSynthStartCopy();
  return (
    <section className="space-y-3">
      <h2 className="text-[15px] leading-5 font-semibold">{start.jobs}</h2>
      <ul className="divide-y border-y">
        {jobs.map((job) => {
          const Icon = valueIn(SERVICE_GLYPHS, job.icon) ?? Bot;
          return (
            <li key={job.id}>
              <button
                type="button"
                className="hover:bg-muted flex w-full min-w-0 items-center gap-2.5 px-1 py-2.5 text-left"
                onClick={(event) => onChoose(job, event.currentTarget)}
              >
                <span
                  data-theme-part="tile"
                  className="bg-accent text-primary grid size-8 shrink-0 place-items-center rounded-lg"
                  aria-hidden
                >
                  <Icon className="size-4" />
                </span>
                <span className="min-w-0 flex-1 wrap-anywhere">
                  <span className="block text-[15px] leading-5 font-semibold">
                    {inLocale(job.title, locale)}
                  </span>
                  <span className="text-muted-foreground block text-[13px] leading-5">
                    {inLocale(job.text, locale)}
                  </span>
                </span>
                <ChevronRight
                  className="text-muted-foreground size-4 shrink-0"
                  aria-hidden
                />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
