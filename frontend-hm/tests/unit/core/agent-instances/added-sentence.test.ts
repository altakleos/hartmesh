import { expect, test } from "@rstest/core";

import {
  ADDED_SENTENCE,
  leadingSentence,
  withoutSentence,
  withSentence,
} from "@/core/agent-instances/added-sentence";

const english = ADDED_SENTENCE["en-US"];
const chinese = ADDED_SENTENCE["zh-CN"];
const OWN = "Sort the seed lists.\n\n  Ask when a date is missing.";

test("the sentence goes in front and comes out again without a trace", () => {
  const added = withSentence(OWN, "en-US");
  expect(added).toBe(`${english}\n\n${OWN}`);
  expect(leadingSentence(added)).toBe(english);
  expect(withoutSentence(added)).toBe(OWN);
  expect(leadingSentence(OWN)).toBeNull();
});

test("instructions that hold it already never get a second one, in either language", () => {
  for (const held of [english, chinese])
    for (const locale of ["en-US", "zh-CN"] as const)
      expect(withSentence(`${held}\n\n${OWN}`, locale)).toBe(
        `${held}\n\n${OWN}`,
      );
  expect(withSentence(`${OWN}\n\n${chinese}`, "en-US")).toBe(
    `${english}\n\n${OWN}`,
  );
  expect(withSentence(`First.\n\n${english}\n\nLast.`, "en-US")).toBe(
    `${english}\n\nFirst.\n\nLast.`,
  );
});

test("empty instructions hold the sentence alone, and none after it", () => {
  expect(withSentence("", "zh-CN")).toBe(chinese);
  expect(withoutSentence(chinese)).toBe("");
});
