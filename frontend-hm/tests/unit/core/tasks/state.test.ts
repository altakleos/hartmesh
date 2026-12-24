import { describe, expect, it } from "@rstest/core";

import type { SynthTask } from "@/core/synth-tasks/api";
import {
  groupScheduled,
  groupTimed,
  taskStanding,
  waitsForOwner,
} from "@/core/tasks/state";

import { ownTask, synthTask } from "../../../fixtures/synth-tasks";

const AT = "2026-12-14T08:20:00Z";
// It was accepted days after its time.
const END = "2026-12-18T09:00:00Z";
const last = { id: "time-1", key: "time-1", at: AT, state: "x" };
const off = { reason: "new_owner", at: AT, previous_owner: "bo" };
const withdrawn = { by: "toni", at: AT };
const paused = { ...synthTask().synth, status: "suspended" };
const once = (overrides: Partial<SynthTask>) =>
  synthTask({
    schedule_type: "once",
    status: "completed",
    next_run_at: null,
    last,
    ended_at: END,
    ...overrides,
  });

describe("how a task of a synth stands", () => {
  it.each<[string, SynthTask, string]>([
    // Each of these also has everything that comes after it.
    [
      "withdrawn",
      synthTask({ withdrawn, status: "cancelled", off, state: "question" }),
      "withdrawn",
    ],
    [
      "paused",
      synthTask({ status: "paused", synth: paused, state: "working" }),
      "paused",
    ],
    [
      "off with a new owner",
      synthTask({ status: "paused", off, synth: paused, state: "question" }),
      "off",
    ],
    [
      "off with nobody",
      synthTask({ off: { ...off, reason: "no_owner" }, state: "question" }),
      "off",
    ],
    [
      "its synth is paused",
      synthTask({ synth: paused, state: "question" }),
      "synthPaused",
    ],
    ["working", synthTask({ state: "working", new_result: true }), "working"],
    ["waiting its turn", synthTask({ state: "waiting" }), "waiting"],
    ["asks", synthTask({ state: "question" }), "question"],
    ["answered", synthTask({ state: "answered" }), "answered"],
    ["changes asked for", synthTask({ state: "changes" }), "changes"],
    ["changed by somebody", synthTask({ state: "changed" }), "edited"],
    ["stopped", synthTask({ state: "stopped" }), "stopped"],
    ["with a result", synthTask({ state: "result" }), "next"],
    ["never started", synthTask({ state: null }), "next"],
  ])("%s", (_name, task, kind) => {
    expect(taskStanding(task).kind).toBe(kind);
  });

  it.each([
    "error",
    "time_limit",
    "no_report",
    "paused",
    "could_not_start",
    "waited_too_long",
    "synth_paused",
  ])("did not finish last time: %s", (state) => {
    expect(taskStanding(synthTask({ state })).kind).toBe("didNotFinish");
  });

  it("has a new result until its owner opened it", () => {
    const next_run_at = "2035-01-01T15:00:00Z";
    expect(taskStanding(synthTask({ new_result: true, next_run_at }))).toEqual({
      kind: "next",
      at: next_run_at,
      newResult: true,
    });
    expect(taskStanding(synthTask({ new_result: false }))).toMatchObject({
      newResult: false,
    });
  });
});

describe("how a task for one time stands", () => {
  it.each<[string, SynthTask, object]>([
    [
      "before its time",
      once({ status: "enabled", next_run_at: AT, state: null, last: null }),
      { kind: "next", at: AT },
    ],
    [
      "scheduled again after a failure",
      once({ status: "enabled", next_run_at: AT, state: "error" }),
      { kind: "didNotFinish" },
    ],
    ["to review", once({ state: "review" }), { kind: "review" }],
    ["done", once({ state: "result" }), { kind: "done", at: END }],
    ["failed", once({ state: "error" }), { kind: "failed" }],
    ["too long", once({ state: "time_limit" }), { kind: "failed" }],
    ["no report", once({ state: "no_report" }), { kind: "noResult" }],
    ["ended by a pause", once({ state: "paused" }), { kind: "interrupted" }],
    ["stopped", once({ state: "stopped" }), { kind: "stopped" }],
    [
      "could not start",
      once({ status: "failed", state: "could_not_start" }),
      { kind: "didNotRun", at: AT },
    ],
    [
      "came while the synth was paused, and it still is",
      once({ status: "failed", state: "synth_paused", synth: paused }),
      { kind: "didNotRun", at: AT },
    ],
    [
      "works on while its synth is paused",
      once({ state: "working", synth: paused }),
      { kind: "synthPaused" },
    ],
  ])("%s", (_name, task, standing) => {
    expect(taskStanding(task)).toMatchObject(standing);
  });
});

it("waits for its owner with a question, an answer, changes or a review", () => {
  const waits = (state: string | null, rest = {}) =>
    waitsForOwner(synthTask({ state, ...rest }));
  expect(
    ["question", "answered", "changes", "review"].every((state) =>
      waits(state),
    ),
  ).toBe(true);
  expect(waits("working") || waits("result") || waits(null)).toBe(false);
  expect(waits("question", { withdrawn })).toBe(false);
});

const ids = (tasks: { id: string }[]) => tasks.map(({ id }) => id);

describe("everything a person has at set times", () => {
  const at = (day: number) => `2035-01-0${day}T08:00:00Z`;
  it("has the question first, then the next time, over both kinds", () => {
    const { active } = groupScheduled([
      ownTask({ id: "own-2", next_run_at: at(2) }),
      synthTask({ id: "synth-3", next_run_at: at(3) }),
      synthTask({ id: "asks-9", next_run_at: at(9), state: "question" }),
      ownTask({
        id: "failed-4",
        next_run_at: at(4),
        latest_scheduled_run: { status: "failed", error: "", finished_at: AT },
      }),
      synthTask({ id: "synth-1", next_run_at: at(1) }),
    ]);
    expect(ids(active)).toEqual([
      "asks-9",
      "synth-1",
      "own-2",
      "synth-3",
      "failed-4",
    ]);
  });

  it("keeps a one-time task among the active ones until its work is settled", () => {
    const states = ["working", "waiting", "question", "answered", "changes"];
    const { active, finished } = groupScheduled(
      [...states, "changed", "review", "result", "error", "stopped"].map(
        (state) => once({ id: state, state }),
      ),
    );
    expect(ids(active).sort()).toEqual([...states, "changed", "review"].sort());
    expect(ids(finished).sort()).toEqual(["error", "result", "stopped"]);
  });

  it("has what is off beside what is paused, and what is withdrawn at the end", () => {
    const groups = groupScheduled([
      synthTask({ id: "off", status: "paused", off }),
      synthTask({ id: "gone", status: "cancelled", withdrawn }),
      ownTask({ id: "own", status: "paused" }),
      once({ id: "did-not-run", status: "failed", state: "could_not_start" }),
      ownTask({ id: "own-done", status: "completed", last_run_at: at(1) }),
    ]);
    expect(groups.active).toEqual([]);
    expect(ids(groups.paused).sort()).toEqual(["off", "own"]);
    expect(ids(groups.finished)).toHaveLength(3);
    // The newest first.
    expect(groups.finished[0]?.id).toBe("own-done");
  });
});

describe("what a synth has at set times", () => {
  it("is in one group each", () => {
    const groups = groupTimed([
      synthTask({ id: "asks", state: "question" }),
      synthTask({ id: "withdrawn", withdrawn, state: "question" }),
      synthTask({ id: "repeats" }),
      synthTask({ id: "paused", status: "paused" }),
      synthTask({ id: "failed", state: "error" }),
      once({ id: "later", status: "enabled", next_run_at: AT, state: null }),
      once({ id: "later-off", status: "paused", off, state: null }),
      once({ id: "works", state: "working" }),
      once({ id: "review", state: "review" }),
      once({ id: "done", state: "result" }),
      once({ id: "did-not-run", status: "failed", state: "could_not_start" }),
      once({ id: "stopped", state: "stopped" }),
    ]);
    expect(ids(groups.waiting).sort()).toEqual(["asks", "review"]);
    expect(ids(groups.scheduled).sort()).toEqual([
      "failed",
      "later",
      "later-off",
      "paused",
      "repeats",
    ]);
    expect(ids(groups.open).sort()).toEqual([
      "did-not-run",
      "stopped",
      "works",
    ]);
    expect(ids(groups.done).sort()).toEqual(["done", "withdrawn"]);
  });
});
