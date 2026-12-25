import type { Localized } from "@/core/connections/types";

import {
  leadingSentence,
  withoutSentence,
  withSentence,
} from "./added-sentence";
import type {
  Sharing,
  SynthJob,
  SynthNeed,
  WrittenInstructions,
} from "./synths";

type Locale = Parameters<typeof withSentence>[1];

/** What a person said in their own words, and what was written from it: nothing where the words are used as they are. */
export interface OwnWords {
  words: string;
  written: WrittenInstructions | null;
}

/** What a person has chosen and typed for a synth that does not exist yet. */
export interface NewSynth {
  /** Whether it was said what the synth should do. */
  begun: boolean;
  /** Null while the person writes the instructions. */
  job: SynthJob | null;
  /** Null with a job, and while the person writes the instructions by hand. */
  own: OwnWords | null;
  name: string;
  nameTyped: boolean;
  brief: string;
  /** The instructions as the job or the person's words gave them, without the added sentence. */
  given: string;
  sharing: Sharing;
}

export const NEW_SYNTH: NewSynth = {
  begun: false,
  job: null,
  own: null,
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
    synth.own !== null ||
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
    synth.own === null &&
    synth.job?.id === job?.id &&
    synth.job?.digest === job?.digest &&
    !hasNewText(synth)
  );
}

/** This job would take the place of the person's own words, so they are asked first. */
export function replacesOwn(synth: NewSynth, job: SynthJob) {
  return !isChosen(synth, job) && hasOwnWords(synth);
}

function isWrittenFrom({ own }: NewSynth, next: OwnWords) {
  return own?.words === next.words && own.written === next.written;
}

/** The person's words, or null while nothing is written from them yet, would take the place of instructions they changed. */
export function replacesOwnWords(synth: NewSynth, next: OwnWords | null) {
  return !(next && isWrittenFrom(synth, next)) && hasOwnWords(synth);
}

function filled(
  synth: NewSynth,
  from: Pick<NewSynth, "job" | "own" | "name" | "given">,
  locale: Locale,
): NewSynth {
  const { given } = from;
  return {
    ...synth,
    ...from,
    begun: true,
    name: synth.nameTyped ? synth.name : from.name,
    brief: leadingSentence(synth.brief) ? withSentence(given, locale) : given,
  };
}

function filledIn(synth: NewSynth, job: SynthJob | null, locale: Locale) {
  return filled(
    synth,
    {
      job,
      own: null,
      name: job ? inLocale(job.name, locale) : "",
      given: job ? inLocale(job.instructions, locale) : "",
    },
    locale,
  );
}

/** Begins with the answer to a description, or with the description itself. */
export function beginWithWords(
  synth: NewSynth,
  own: OwnWords,
  locale: Locale,
): NewSynth {
  if (isWrittenFrom(synth, own)) return synth;
  const { words, written } = own;
  return filled(
    synth,
    {
      job: null,
      own,
      name: written?.name ?? "",
      given: written?.instructions ?? words,
    },
    locale,
  );
}

/** What the work is best done with. A person writes in one language, which stands in the place of both. */
export function needsOf({ job, own }: NewSynth): SynthNeed[] {
  if (job) return job.needs;
  return (own?.written?.needs ?? []).map((need) =>
    "file" in need ? { ...need, file: { en: need.file, zh: need.file } } : need,
  );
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
