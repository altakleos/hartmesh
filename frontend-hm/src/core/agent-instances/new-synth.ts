import type { Localized } from "@/core/connections/types";

import {
  leadingSentence,
  withoutSentence,
  withSentence,
} from "./added-sentence";
import type { Sharing, SynthJob } from "./synths";

type Locale = Parameters<typeof withSentence>[1];

/** What a person has chosen and typed for a synth that does not exist yet. */
export interface NewSynth {
  /** Whether it was said what the synth should do. */
  begun: boolean;
  /** Null while the person writes the instructions. */
  job: SynthJob | null;
  name: string;
  nameTyped: boolean;
  brief: string;
  /** The instructions as the job gave them, without the added sentence. */
  given: string;
  sharing: Sharing;
}

export const NEW_SYNTH: NewSynth = {
  begun: false,
  job: null,
  name: "",
  nameTyped: false,
  brief: "",
  given: "",
  sharing: "private",
};

/** A text of the list as this reader sees it. */
export function inLocale(text: Localized, locale: Locale) {
  return locale === "zh-CN" ? text.zh : text.en;
}

/** The instructions hold something the person wrote. */
export function hasOwnWords(synth: NewSynth) {
  const words = withoutSentence(synth.brief).trim();
  return words !== "" && words !== synth.given.trim();
}

/** Leaving would lose something. */
export function isDirty(synth: NewSynth) {
  return (
    synth.job !== null ||
    synth.nameTyped ||
    synth.sharing === "shared" ||
    hasOwnWords(synth)
  );
}

/** The chosen job has other instructions by now than those the person began with. */
export function hasNewText({ job, given }: NewSynth) {
  return job !== null && !Object.values(job.instructions).includes(given);
}

function isChosen(synth: NewSynth, job: SynthJob | null) {
  return (
    synth.begun &&
    synth.job?.id === job?.id &&
    synth.job?.digest === job?.digest &&
    !hasNewText(synth)
  );
}

/** This job would take the place of the person's own words, so they are asked first. */
export function replacesOwn(synth: NewSynth, job: SynthJob) {
  return !isChosen(synth, job) && hasOwnWords(synth);
}

function filledIn(synth: NewSynth, job: SynthJob | null, locale: Locale) {
  const given = job ? inLocale(job.instructions, locale) : "";
  return {
    ...synth,
    begun: true,
    job,
    name: synth.nameTyped ? synth.name : job ? inLocale(job.name, locale) : "",
    brief: leadingSentence(synth.brief) ? withSentence(given, locale) : given,
    given,
  };
}

/** Begins with a job, or with the person's own words where there is none. */
export function begin(
  synth: NewSynth,
  job: SynthJob | null,
  locale: Locale,
): NewSynth {
  if (isChosen(synth, job)) return synth;
  const next = filledIn(synth, job, locale);
  return !job && hasOwnWords(synth) ? { ...next, brief: synth.brief } : next;
}

/** The person keeps their words: only the same job in newer words is taken note of. */
export function keepOwn(synth: NewSynth, job: SynthJob): NewSynth {
  return synth.job?.id === job.id ? { ...synth, job } : synth;
}

export function typeName(synth: NewSynth, name: string): NewSynth {
  return { ...synth, name, nameTyped: name.trim() !== "" };
}

export function chooseSharing(
  synth: NewSynth,
  sharing: Sharing,
  locale: Locale,
): NewSynth {
  if (synth.sharing === sharing) return synth;
  return {
    ...synth,
    sharing,
    brief:
      sharing === "shared"
        ? withSentence(synth.brief, locale)
        : withoutSentence(synth.brief),
  };
}

/** The list was read again because the job had changed under the person's eyes. */
export function readAnew(
  synth: NewSynth,
  jobs: readonly SynthJob[],
  locale: Locale,
): NewSynth {
  if (!synth.job) return synth;
  const now = jobs.find((job) => job.id === synth.job!.id);
  // What a job that is gone had filled in now belongs to the person.
  if (!now) return { ...synth, job: null, nameTyped: true, given: "" };
  if (now.digest === synth.job.digest) return synth;
  return hasOwnWords(synth)
    ? keepOwn(synth, now)
    : filledIn(synth, now, locale);
}
