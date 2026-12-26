import { afterEach, expect, rs, test } from "@rstest/core";

import {
  forgetKeptSynths,
  keepSynth,
  keptSynthKey,
  readKeptSynth,
} from "@/core/agent-instances/kept-synth";
import { forgetKeptDrafts } from "@/core/threads/kept-draft";

const key = keptSynthKey("alice", "new");

afterEach(() => {
  rs.restoreAllMocks();
  sessionStorage.clear();
});

test("keeps a value in this tab, and drops it without one", () => {
  keepSynth(key, { words: "Sort them." });
  expect(readKeptSynth(key)).toEqual({ words: "Sort them." });
  expect(readKeptSynth(keptSynthKey("bob", "new"))).toBeUndefined();
  keepSynth(key);
  expect(readKeptSynth(key)).toBeUndefined();
  sessionStorage.setItem(key, "{");
  expect(readKeptSynth(key)).toBeUndefined();
});

test("leaves no older text behind where writing fails", () => {
  keepSynth(key, { words: "old" });
  rs.spyOn(sessionStorage, "setItem").mockImplementation(() => {
    throw new Error("full");
  });
  keepSynth(key, { words: "newer" });
  expect(readKeptSynth(key)).toBeUndefined();
});

test("forgets every kept text, and nothing else", () => {
  keepSynth(key, { words: "a" });
  keepSynth(keptSynthKey("bob", `copy:${"a".repeat(32)}`), { name: "b" });
  sessionStorage.setItem("other", "stays");
  forgetKeptSynths();
  expect(sessionStorage.length).toBe(1);
  expect(sessionStorage.getItem("other")).toBe("stays");
});

test("goes with the drafts that signing out forgets", async () => {
  keepSynth(key, { words: "a" });
  await forgetKeptDrafts();
  expect(readKeptSynth(key)).toBeUndefined();
});
