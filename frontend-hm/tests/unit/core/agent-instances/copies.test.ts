import { expect, test } from "@rstest/core";

import {
  mayCopy,
  noPlaceFor,
  suggestedName,
} from "@/core/agent-instances/copies";
import { selectAgentInstances } from "@/core/features/api";
import { enUS } from "@/core/i18n/locales/en-US";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

import { synthDetail } from "../../../fixtures/synth";

const length = (text: string) => Array.from(text).length;

test.each([
  ["English", synthStartEn.copy.named, "Nova (shared)", " (shared)"],
  ["Chinese", synthStartZh.copy.named, "Nova（共享）", "（共享）"],
] as const)(
  "a name in %s is cut only as far as the limit asks",
  (_language, named, short, added) => {
    expect(suggestedName("Nova", named)).toBe(short);
    const fits = "n".repeat(128 - length(added));
    expect(suggestedName(fits, named)).toBe(fits + added);
    const long = suggestedName("🌱".repeat(128), named);
    expect(length(long)).toBe(128);
    expect(long).toBe("🌱".repeat(128 - length(added)) + added);
    const gap = suggestedName(`${fits.slice(1)} rest`, named);
    expect(gap).toBe(fits.slice(1) + added);
  },
);

test("only one's own finished private synth can be copied, a paused one too", () => {
  const own = synthDetail({ sharing: "private" });
  expect(mayCopy(own)).toBe(true);
  expect(mayCopy({ ...own, status: "suspended" })).toBe(true);
  expect(mayCopy({ ...own, status: "deleted" })).toBe(false);
  expect(mayCopy({ ...own, status: "provisioning" })).toBe(false);
  expect(mayCopy({ ...own, access: "shared" })).toBe(false);
  expect(mayCopy({ ...own, sharing: "shared" })).toBe(false);
});

const refusals = enUS.synths.refusals;
const counts = { allowed: 10, inUse: 4, perUser: 5, mine: 2 };
const member = { noRoom: false, provider: null };
test("says why there is no place, and nothing while there is one", () => {
  const why = (
    change: Partial<typeof counts>,
    reader: { noRoom: boolean; provider: string | null } = member,
  ) => noPlaceFor(enUS, { ...counts, ...change }, reader);
  expect(why({})).toBeNull();
  expect(why({ mine: 5 })).toEqual([refusals["synth-owner-limit"].self(5, 5)]);
  expect(why({ mine: 6 })).toEqual([enUS.synths.list.overAllowance(6, 5)]);
  expect(why({ inUse: 10 })).toEqual([refusals["synth-limit"].owner(10)]);
  expect(why({ inUse: 11 })).toEqual([enUS.synths.company.over(11, 10)]);
  expect(why({ inUse: 10 }, { noRoom: false, provider: "Acme" })).toEqual([
    refusals["synth-limit"].owner(10),
    refusals["synth-limit"].administrator("Acme"),
  ]);
  expect(why({}, { noRoom: true, provider: null })).toEqual([
    enUS.synths.list.noStorageMember,
  ]);
});

test("the server says whether a shared copy can be made", () => {
  const agents = { enabled: true, execution: "ready" };
  const start = (features: object) =>
    selectAgentInstances(features as never).start;
  expect(start({ agent_instances: agents, synth_start: true })).toBe(true);
  for (const synth_start of [undefined, false, "true"])
    expect(start({ agent_instances: agents, synth_start })).toBeUndefined();
  expect(
    start({
      agent_instances: { ...agents, enabled: false },
      synth_start: true,
    }),
  ).toBeUndefined();
});
