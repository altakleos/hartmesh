import { afterEach, expect, test } from "@rstest/core";

import type { CreateSynth } from "@/core/agent-instances/synths";
import {
  clearCreation,
  earlierCreationID,
  matchesCreation,
  readCreation,
  rememberCreation,
} from "@/core/agent-instances/unfinished";

const request: CreateSynth = {
  creation_id: "a".repeat(32),
  name: "Researcher",
  sharing: "shared",
  brief: "Read the reports.",
  settings: { skills: ["search"] },
};
const KEY = "deerflow.agent-instances.unfinished.alice";
afterEach(() => localStorage.clear());

test("remembers the exact creation body under its account's key", () => {
  expect(rememberCreation("alice", request)).toBe(true);
  expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual(request);
  expect(readCreation("alice")).toEqual(request);
  expect(readCreation("bob")).toBeNull();
});
test("remembers what a shared copy is made from", () => {
  const copy = { ...request, settings: undefined, copy_of: "b".repeat(32) };
  rememberCreation("alice", copy);
  expect(readCreation("alice")).toEqual(copy);
  rememberCreation("alice", { ...copy, copy_of: "Researcher" });
  expect(readCreation("alice")).toBeNull();
});
test("remembers the job a creation began with", () => {
  const job = { id: "sort-seeds", digest: "c".repeat(64) };
  const begun = { ...request, settings: undefined, job };
  rememberCreation("alice", begun);
  expect(readCreation("alice")).toEqual(begun);
  rememberCreation("alice", { ...begun, job: { ...job, digest: "changed" } });
  expect(readCreation("alice")).toBeNull();
});
test("remembers what the person's own words need", () => {
  const needs = [
    { file: "a map", for: "message" as const },
    { service: "sample-mail" },
    { time: "every spring" },
  ];
  const begun = { ...request, settings: undefined, needs };
  rememberCreation("alice", begun);
  expect(readCreation("alice")).toEqual(begun);
  rememberCreation("alice", {
    ...begun,
    needs: [{ file: "a map" } as never],
  });
  expect(readCreation("alice")).toBeNull();
});
test("matches the unfinished entry by name", () => {
  expect(matchesCreation(request, { name: "Researcher" })).toBe(true);
  expect(matchesCreation(request, { name: "Another" })).toBe(false);
});
test("clears only the owning account's creation", () => {
  rememberCreation("alice", request);
  rememberCreation("bob", request);
  expect(clearCreation("alice")).toBe(true);
  expect(readCreation("alice")).toBeNull();
  expect(readCreation("bob")).toEqual(request);
});
test.each([
  "invalid json",
  "null",
  "[]",
  "{}",
  JSON.stringify({ ...request, creation_id: "bad" }),
  JSON.stringify({ ...request, sharing: "company" }),
  // What an earlier version remembered, which no longer names a request.
  JSON.stringify({
    body: { creation_id: "a".repeat(32), name: "Researcher" },
    definition_name: null,
    copy_of: null,
  }),
])("ignores invalid or unrelated browser records", (raw) => {
  localStorage.setItem(KEY, raw);
  expect(readCreation("alice")).toBeNull();
});
test("gives the id of an unanswered press to the same request alone", () => {
  const { creation_id: id, ...body } = request;
  expect(earlierCreationID("alice", body)).toBeUndefined();
  rememberCreation("alice", request);
  expect(earlierCreationID("alice", body)).toBe(id);
  expect(earlierCreationID("bob", body)).toBeUndefined();
  expect(
    earlierCreationID("alice", { ...body, brief: "Other." }),
  ).toBeUndefined();
  expect(
    earlierCreationID("alice", { ...body, settings: undefined }),
  ).toBeUndefined();
});
