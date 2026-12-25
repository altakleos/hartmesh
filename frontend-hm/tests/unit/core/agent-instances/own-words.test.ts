import { beforeEach, expect, rs, test } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "/backend" }));
import { ADDED_SENTENCE } from "@/core/agent-instances/added-sentence";
import {
  begin,
  beginWithWords,
  chooseSharing,
  isDirty,
  needsOf,
  NEW_SYNTH,
  replacesOwnWords,
  typeName,
} from "@/core/agent-instances/new-synth";
import {
  writeInstructions,
  type SynthJob,
  type WrittenInstructions,
} from "@/core/agent-instances/synths";
import { fetch } from "@/core/api/fetcher";

const WORDS = "I sort our seed lists, every spring.";
const written: WrittenInstructions = {
  kind: "written",
  name: "Seed keeper",
  instructions: "Sort by year.\nAsk for a missing year.",
  needs: [
    { file: "a map", for: "message" },
    { service: "sample-mail" },
    { time: "every spring" },
  ],
};
const own = { words: WORDS, written };
const asTheyAre = { words: WORDS, written: null };
const both = (text: string) => ({ en: text, zh: text });
const maps: SynthJob = {
  id: "maps",
  digest: "maps-1",
  icon: null,
  title: both("Read maps"),
  text: both("Reads maps"),
  name: both("Map reader"),
  instructions: both("Name every river."),
  needs: [],
  first: null,
};
beforeEach(() => {
  rs.mocked(fetch).mockReset();
});

test("an answer fills in the second step", () => {
  const synth = beginWithWords(NEW_SYNTH, own, "en-US");
  expect(synth).toMatchObject({
    begun: true,
    job: null,
    own,
    name: "Seed keeper",
    brief: written.instructions,
  });
  expect(isDirty(synth)).toBe(true);
  expect(needsOf(synth)).toEqual([
    { file: both("a map"), for: "message" },
    { service: "sample-mail" },
    { time: "every spring" },
  ]);
});

test("a typed name and the choice of colleagues stay", () => {
  const before = chooseSharing(
    typeName(begin(NEW_SYNTH, maps, "en-US"), "Nova"),
    "shared",
    "en-US",
  );
  expect(beginWithWords(before, own, "en-US")).toMatchObject({
    job: null,
    name: "Nova",
    brief: `${ADDED_SENTENCE["en-US"]}\n\n${written.instructions}`,
    sharing: "shared",
  });
});

test("the words as they are bring no name and no needs", () => {
  const synth = beginWithWords(NEW_SYNTH, asTheyAre, "en-US");
  expect(synth).toMatchObject({ name: "", brief: WORDS, own: asTheyAre });
  expect(needsOf(synth)).toEqual([]);
  expect(replacesOwnWords(synth, null)).toBe(false);
});

test("the same again changes nothing, anything else asks about changed instructions", () => {
  const begun = beginWithWords(NEW_SYNTH, own, "en-US");
  const changed = { ...begun, brief: "Sort by colour." };
  expect(beginWithWords(changed, own, "en-US")).toBe(changed);
  expect(replacesOwnWords(changed, own)).toBe(false);
  expect(replacesOwnWords(changed, asTheyAre)).toBe(true);
  expect(replacesOwnWords(changed, null)).toBe(true);
  expect(replacesOwnWords(begun, null)).toBe(false);
});

test("a job, or writing by hand, leaves the person's words behind", () => {
  const begun = beginWithWords(NEW_SYNTH, own, "en-US");
  expect(begin(begun, maps, "en-US")).toMatchObject({
    job: maps,
    own: null,
    name: "Map reader",
  });
  expect(begin(begun, null, "en-US")).toMatchObject({
    job: null,
    own: null,
    name: "",
    brief: "",
  });
  const changed = { ...begun, brief: "Sort by colour." };
  const byHand = begin(changed, null, "en-US");
  expect(byHand).toMatchObject({ own: null, brief: "Sort by colour." });
  expect(needsOf(byHand)).toEqual([]);
});

test("asks for instructions, and waits longer than for anything else", async () => {
  const timeout = rs.spyOn(AbortSignal, "timeout");
  rs.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify(written)));
  const stopped = new AbortController();
  await expect(
    writeInstructions({ text: WORDS, asked: true }, stopped.signal),
  ).resolves.toEqual(written);
  const [url, init] = rs.mocked(fetch).mock.calls[0]!;
  expect(url).toBe("/backend/api/agent-instances/instructions");
  expect(init).toMatchObject({
    method: "POST",
    body: JSON.stringify({ text: WORDS, asked: true }),
  });
  // The server gives up after 45 seconds and says so itself.
  expect(timeout.mock.calls[0]![0]).toBeGreaterThan(45_000);
  stopped.abort();
  expect(init!.signal!.aborted).toBe(true);
  timeout.mockRestore();
});
