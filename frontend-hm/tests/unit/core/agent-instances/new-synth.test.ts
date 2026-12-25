import { expect, test } from "@rstest/core";

import { ADDED_SENTENCE } from "@/core/agent-instances/added-sentence";
import {
  begin,
  chooseSharing,
  isDirty,
  keepOwn,
  NEW_SYNTH,
  readAnew,
  replacesOwn,
  typeName,
  type NewSynth,
} from "@/core/agent-instances/new-synth";
import type { SynthJob } from "@/core/agent-instances/synths";

const SENTENCE = ADDED_SENTENCE["en-US"];

function job(id: string, overrides: Partial<SynthJob> = {}): SynthJob {
  const both = (text: string) => ({ en: text, zh: `${text}（中）` });
  return {
    id,
    digest: `${id}-1`,
    icon: null,
    title: both(`${id} title`),
    text: both(`${id} text`),
    name: both(`${id} name`),
    instructions: both(`${id} instructions`),
    needs: [{ file: both("A map"), for: "message" }],
    first: null,
    ...overrides,
  };
}
const maps = job("maps");
const seeds = job("seeds");
const start = (chosen: SynthJob | null = maps, from: NewSynth = NEW_SYNTH) =>
  begin(from, chosen, "en-US");
const write = (synth: NewSynth, brief: string): NewSynth => ({
  ...synth,
  brief,
});

test("a job fills in the name and the instructions, for one person alone", () => {
  expect(NEW_SYNTH.sharing).toBe("private");
  expect(isDirty(NEW_SYNTH)).toBe(false);
  expect(start()).toMatchObject({
    begun: true,
    job: maps,
    name: "maps name",
    brief: "maps instructions",
    sharing: "private",
  });
  expect(isDirty(start())).toBe(true);
  expect(begin(NEW_SYNTH, maps, "zh-CN")).toMatchObject({
    name: "maps name（中）",
    brief: "maps instructions（中）",
  });
});

test("the same job again changes nothing", () => {
  const own = write(typeName(start(), "Nova"), "Own words.");
  expect(replacesOwn(own, maps)).toBe(false);
  expect(start(maps, own)).toBe(own);
});

test("another job replaces what nobody has touched without a question", () => {
  const before = start();
  expect(replacesOwn(before, seeds)).toBe(false);
  expect(start(seeds, before)).toMatchObject({
    job: seeds,
    name: "seeds name",
    brief: "seeds instructions",
  });
  const emptied = write(before, " \n");
  expect(replacesOwn(emptied, seeds)).toBe(false);
});

test("another job asks before it takes the place of the person's own words", () => {
  const own = write(start(), "maps instructions, and mind the scale");
  expect(replacesOwn(own, seeds)).toBe(true);
  expect(keepOwn(own, seeds)).toBe(own);
  expect(start(seeds, own).brief).toBe("seeds instructions");
});

test("a typed name stays, and a name taken out again does not", () => {
  const typed = typeName(start(), "Nova");
  expect(start(seeds, typed).name).toBe("Nova");
  expect(start(seeds, typeName(typed, " ")).name).toBe("seeds name");
});

test("writing the instructions oneself lets go of the job and keeps changed words", () => {
  expect(start(null, start())).toMatchObject({
    begun: true,
    job: null,
    name: "",
    brief: "",
  });
  const own = write(typeName(start(), "Nova"), "Own words.");
  const byHand = start(null, own);
  expect(byHand).toMatchObject({
    job: null,
    name: "Nova",
    brief: "Own words.",
  });
  expect(replacesOwn(byHand, maps)).toBe(true);
  expect(start(null, byHand)).toBe(byHand);
  expect(isDirty(start(null))).toBe(false);
});

test("the sentence comes and goes with the choice, and is nobody's own words", () => {
  const shared = chooseSharing(start(), "shared", "en-US");
  expect(shared.brief).toBe(`${SENTENCE}\n\nmaps instructions`);
  expect(replacesOwn(shared, seeds)).toBe(false);
  expect(start(seeds, shared).brief).toBe(`${SENTENCE}\n\nseeds instructions`);
  expect(start(null, shared).brief).toBe(SENTENCE);
  expect(chooseSharing(shared, "private", "en-US").brief).toBe(
    "maps instructions",
  );

  const takenOut = write(shared, "maps instructions");
  expect(start(seeds, takenOut).brief).toBe("seeds instructions");
  expect(chooseSharing(takenOut, "shared", "en-US")).toBe(takenOut);

  const reworded = write(shared, "Keep to yourself what is private. More.");
  expect(replacesOwn(reworded, seeds)).toBe(true);
  expect(chooseSharing(reworded, "private", "en-US").brief).toBe(
    "Keep to yourself what is private. More.",
  );
});

test("a job that changed meanwhile is shown as it is now, around the person's own words", () => {
  const now = job("maps", {
    digest: "maps-2",
    name: { en: "Map reader", zh: "Map reader" },
    instructions: { en: "Read maps twice.", zh: "Read maps twice." },
    needs: [],
  });
  const shared = chooseSharing(start(), "shared", "en-US");
  expect(readAnew(shared, [seeds, now], "en-US")).toMatchObject({
    job: now,
    name: "Map reader",
    brief: `${SENTENCE}\n\nRead maps twice.`,
    sharing: "shared",
  });
  const own = write(typeName(start(), "Nova"), "Own words.");
  expect(readAnew(own, [now], "en-US")).toMatchObject({
    job: now,
    name: "Nova",
    brief: "Own words.",
  });
  expect(replacesOwn(own, now)).toBe(true);
  expect(keepOwn(own, now)).toMatchObject({ job: now, brief: "Own words." });
});

test("a job that is gone leaves its words to the person", () => {
  const left = readAnew(start(), [seeds], "en-US");
  expect(left).toMatchObject({
    job: null,
    name: "maps name",
    brief: "maps instructions",
  });
  expect(replacesOwn(left, seeds)).toBe(true);
  const same = start();
  expect(readAnew(same, [maps], "en-US")).toBe(same);
});
