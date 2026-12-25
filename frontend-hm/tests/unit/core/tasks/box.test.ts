import { expect, it } from "@rstest/core";

import type { SynthTask, TaskTime } from "@/core/synth-tasks/api";
import { taskBox } from "@/core/tasks/box";

import { synthTask, taskTime } from "../../../fixtures/synth-tasks";

const NEXT = "2035-01-01T15:00:00Z";
const AT = "2026-12-14T08:20:00Z";
const paused = { ...synthTask().synth, status: "suspended" };
const last = (state: string, rest: Partial<TaskTime> = {}) =>
  taskTime({ at: AT, state, ...rest });
const skipped = (reason: string) =>
  last("skipped", {
    skipped: { reason, count: 1, first_at: AT, last_at: AT, work_id: null },
  });
const once = {
  schedule_type: "once",
  status: "completed",
  next_run_at: null,
} as const;
const off = { reason: "new_owner", at: AT, previous_owner: "bo" };
const withdrawn = { by: "toni", at: AT };

it.each<[string, Partial<SynthTask>, ReturnType<typeof taskBox>]>([
  // Each of the first ones also has what the later ones have.
  [
    "withdrawn",
    { withdrawn, off, synth: paused, state: "question" },
    { kind: "withdrawn" },
  ],
  [
    "off",
    { off, status: "paused", synth: paused, last: skipped("question") },
    { kind: "off" },
  ],
  [
    "paused",
    { status: "paused", synth: paused, state: "question" },
    { kind: "paused" },
  ],
  [
    "its synth is paused",
    { synth: paused, state: "question", last: skipped("question") },
    { kind: "synthPaused" },
  ],
  [
    "skipped, and the question is still open",
    { state: "question", last: skipped("question") },
    { kind: "skipped", at: AT, because: "question" },
  ],
  [
    "skipped, and answered since",
    { state: "answered", last: skipped("question") },
    { kind: "skipped", at: AT, because: "answered" },
  ],
  [
    "skipped, and the changes are not made",
    { state: "changes", last: skipped("changes") },
    { kind: "skipped", at: AT, because: "changes" },
  ],
  [
    "skipped, and still at work",
    { state: "working", last: skipped("working") },
    { kind: "skipped", at: AT, because: "working" },
  ],
  [
    "skipped, and what it waited for is done",
    { state: "result", last: skipped("question") },
    { kind: "next", at: NEXT, last: null },
  ],
  [
    "could not start",
    { state: "could_not_start", last: last("could_not_start") },
    { kind: "didNotStart", why: "could_not_start", at: AT, once: false },
  ],
  [
    "its only time came while the synth was paused",
    { ...once, status: "failed", state: "synth_paused", last: last("x") },
    { kind: "didNotStart", why: "synth_paused", at: AT, once: true },
  ],
  [
    "the same, and the synth still is",
    {
      ...once,
      status: "failed",
      synth: paused,
      state: "synth_paused",
      last: last("x"),
    },
    { kind: "didNotStart", why: "synth_paused", at: AT, once: true },
  ],
  ["its turn has not come", { state: "waiting" }, { kind: "waiting" }],
  ["never ran", { state: null, last: null }, { kind: "first", at: NEXT }],
  [
    "done last time",
    { state: "result", last: last("result") },
    { kind: "next", at: NEXT, last: { kind: "done", at: AT } },
  ],
  [
    "stopped last time",
    { state: "stopped", last: last("stopped") },
    { kind: "next", at: NEXT, last: { kind: "stopped", at: AT } },
  ],
  [
    "asks, and nothing was skipped",
    { state: "question", last: last("question"), next_blocked: "question" },
    { kind: "holding", because: "question" },
  ],
  [
    "answered, and not resumed",
    { state: "answered", last: last("answered"), next_blocked: "answered" },
    { kind: "holding", because: "answered" },
  ],
  [
    "answered, and its new date goes on with it",
    { schedule_type: "once", state: "answered", last: last("answered") },
    { kind: "next", at: NEXT, last: null },
  ],
  [
    "asks, and has no next time",
    { ...once, state: "question", last: last("question") },
    null,
  ],
  [
    "its owner may not start work",
    { state: "result", last: last("result"), next_blocked: "ceiling" },
    { kind: "notAllowed", at: NEXT },
  ],
  [
    "the same, and it was tried",
    {
      state: "could_not_start",
      last: last("could_not_start"),
      next_blocked: "ceiling",
    },
    { kind: "didNotStart", why: "could_not_start", at: AT, once: false },
  ],
  // The box of the work says it, with the next time.
  ["at work", { state: "working", last: last("working") }, null],
  ["failed", { state: "error", last: last("error") }, null],
  ["too long", { state: "time_limit", last: last("time_limit") }, null],
  ["no report", { state: "no_report", last: last("no_report") }, null],
  ["paused in the middle", { state: "paused", last: last("paused") }, null],
  ["done, only once", { ...once, state: "result", last: last("x") }, null],
  ["to review", { ...once, state: "review", last: last("x") }, null],
  [
    "scheduled again after it failed",
    { schedule_type: "once", state: "error", last: last("error") },
    { kind: "next", at: NEXT, last: null },
  ],
])("%s", (_name, task, box) => {
  expect(taskBox(synthTask({ next_run_at: NEXT, ...task }))).toEqual(box);
});
