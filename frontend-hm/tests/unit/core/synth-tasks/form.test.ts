import { describe, expect, it } from "@rstest/core";

import type { WorkPolicy } from "@/core/agents/types";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import {
  allowedPreset,
  blankTask,
  copyOf,
  detailsFilled,
  problems,
  requestOf,
  reviewed,
  reviewIsOpen,
  whenChoices,
  whenOf,
  type TaskDraft,
} from "@/core/synth-tasks/form";

import { SYNTH_ID, synthView } from "../../../fixtures/synth";

const mine = synthView();
const theirs = synthView({ id: "b".repeat(32), access: "shared" });
const schedule = {
  schedule_type: "cron" as const,
  schedule_spec: { cron: "0 8 * * 1" },
  timezone: "America/Denver",
};
const file = { kind: "space_file" as const, space_id: "home-1", path: "a.csv" };
const draft = (changes: Partial<TaskDraft> = {}): TaskDraft => ({
  ...blankTask({ who: null, when: "repeats" }),
  words: " Count the shelves. ",
  schedule,
  ...changes,
});
const strict: WorkPolicy = { review_required: true };
const open: WorkPolicy = {
  review_required: false,
  responsibilities: [{ key: "stock", label: "Stock" }],
};

describe("when a task may run", () => {
  it("is asked by who does it, and by who gives it", () => {
    expect(whenChoices(null)).toEqual(["once", "repeats"]);
    expect(whenChoices(mine)).toEqual(["now", "once", "repeats"]);
    expect(whenChoices(theirs)).toEqual([]);
  });

  it("comes back when somebody is chosen and left again", () => {
    for (const when of ["now", "once", "repeats"] as const) {
      const chosen = draft({ who: SYNTH_ID, when });
      expect(whenOf(chosen, mine)).toBe(when);
      expect(whenOf({ ...chosen, who: theirs.id }, theirs)).toBe("now");
      expect(whenOf({ ...chosen, who: null }, null)).toBe(
        when === "now" ? "repeats" : when,
      );
      expect(whenOf(chosen, mine)).toBe(when);
    }
  });

  it("is once a day at most for a synth", () => {
    for (const preset of ["hourly", "custom", "interval"] as const) {
      expect(allowedPreset(preset, true)).toBe("daily");
      expect(allowedPreset(preset, false)).toBe(preset);
    }
    for (const preset of ["daily", "weekly", "monthly"] as const)
      expect(allowedPreset(preset, true)).toBe(preset);
  });
});

describe("who looks at the result", () => {
  it("is as the brief says, and only the owner may choose where it leaves that open", () => {
    const once = draft({ who: SYNTH_ID, when: "once" });
    expect(reviewed(once, mine, undefined)).toBe(true);
    expect(reviewed(once, mine, strict)).toBe(true);
    expect(reviewed(once, mine, open)).toBe(false);
    expect(reviewIsOpen(once, mine, strict)).toBe(false);
    expect(reviewIsOpen(once, mine, undefined)).toBe(false);
    expect(reviewIsOpen(once, mine, open)).toBe(true);
    expect(reviewIsOpen(once, theirs, open)).toBe(false);
    const asked = { ...once, beside: { [SYNTH_ID]: { review: true } } };
    expect(reviewed(asked, mine, open)).toBe(true);
  });

  it("is nobody for a task that repeats", () => {
    const weekly = draft({ who: SYNTH_ID, when: "repeats" });
    expect(reviewed(weekly, mine, strict)).toBe(false);
    expect(reviewIsOpen(weekly, mine, open)).toBe(false);
  });
});

describe("what is sent", () => {
  it("is a scheduled task of the assistant, named by the server", () => {
    expect(requestOf(draft({ done: " All forty. " }), null)).toEqual({
      kind: "own",
      body: {
        prompt: "Count the shelves.",
        done_when: "All forty.",
        context_mode: "fresh_thread_per_run",
        thread_id: null,
        ...schedule,
      },
    });
    const { body } = requestOf(
      draft({ same: true, conversation: "chat-1" }),
      null,
    );
    expect(body).toMatchObject({
      done_when: null,
      context_mode: "reuse_thread",
      thread_id: "chat-1",
    });
  });

  it("is work that starts at once, with what its owner chose", () => {
    const now = draft({
      who: SYNTH_ID,
      when: "now",
      beside: {
        [SYNTH_ID]: { files: [file], responsibility: "stock", review: true },
      },
    });
    expect(requestOf(now, mine, open)).toEqual({
      kind: "start",
      instance: SYNTH_ID,
      body: {
        objective: "Count the shelves.",
        success_criteria: "",
        responsibility: "stock",
        sources: [file],
        open_to_everyone: false,
        review_required: true,
      },
    });
    expect(requestOf(now, mine, strict).body).toEqual({
      objective: "Count the shelves.",
      success_criteria: "",
      responsibility: null,
      sources: [file],
      open_to_everyone: false,
    });
  });

  it("is work for now from a colleague, whatever time was chosen before", () => {
    const weekly = draft({ who: theirs.id, when: "repeats" });
    expect(requestOf(weekly, theirs, open)).toEqual({
      kind: "start",
      instance: theirs.id,
      body: {
        objective: "Count the shelves.",
        success_criteria: "",
        responsibility: null,
        sources: [],
        open_to_everyone: false,
      },
    });
  });

  it("is a synth's task with its times", () => {
    const weekly = draft({ who: SYNTH_ID, done: "All forty." });
    expect(requestOf(weekly, mine, open)).toEqual({
      kind: "timed",
      body: {
        instance_id: SYNTH_ID,
        objective: "Count the shelves.",
        success_criteria: "All forty.",
        responsibility: null,
        sources: [],
        open_to_everyone: false,
        ...schedule,
      },
    });
    expect(
      requestOf({ ...weekly, when: "once" }, mine, open).body,
    ).toMatchObject({ review_required: false });
  });

  it("says whether it is open only for a synth that others can use", () => {
    for (const when of ["now", "repeats"] as const) {
      const opened = draft({ who: SYNTH_ID, when, open: true });
      const body = (doer: typeof mine | null) =>
        requestOf(opened, doer, open).body;
      expect(body(mine)).toMatchObject({ open_to_everyone: true });
      for (const doer of [synthView({ sharing: "private" }), null])
        expect(body(doer)).not.toHaveProperty("open_to_everyone");
    }
  });

  it("never holds the files or the responsibility of another synth", () => {
    const other = draft({
      who: SYNTH_ID,
      beside: { [theirs.id]: { files: [file], responsibility: "stock" } },
    });
    expect(requestOf(other, mine, open).body).toMatchObject({
      sources: [],
      responsibility: null,
    });
  });
});

describe("what is missing or too long", () => {
  it("names each field once", () => {
    expect(problems(draft(), null)).toEqual({});
    expect(problems(draft({ words: " \n" }), null)).toEqual({ words: "empty" });
    expect(problems(draft({ same: true }), null)).toEqual({
      conversation: "empty",
    });
    expect(problems(draft({ same: true, who: SYNTH_ID }), mine)).toEqual({});
  });

  it("counts characters as people do, and only for a synth", () => {
    const words = "🧾".repeat(4096);
    expect(problems(draft({ words, who: SYNTH_ID }), mine)).toEqual({});
    const longer = { words: words + "x", done: words + "x" };
    expect(problems(draft({ ...longer, who: SYNTH_ID }), mine)).toEqual({
      words: "long",
      done: "long",
    });
    expect(problems(draft(longer), null)).toEqual({});
  });

  it("names a synth that cannot be given work", () => {
    const task = draft({ who: SYNTH_ID });
    const paused = synthView({ status: "suspended" });
    const alone = synthView({ owner_id: null });
    expect(problems(task, paused)).toEqual({ who: "paused" });
    expect(problems(task, alone)).toEqual({ who: "ownerless" });
    expect(problems(task, undefined)).toEqual({ who: "gone" });
  });
});

it("opens the details when something in them is filled in", () => {
  expect(detailsFilled(draft(), null)).toBe(false);
  expect(detailsFilled(draft({ done: "x" }), null)).toBe(true);
  expect(detailsFilled(draft({ same: true }), null)).toBe(true);
  expect(detailsFilled(draft({ same: true, who: SYNTH_ID }), mine)).toBe(false);
  expect(
    detailsFilled(
      draft({ who: SYNTH_ID, beside: { [SYNTH_ID]: { files: [file] } } }),
      mine,
    ),
  ).toBe(true);
});

describe("where the words came from", () => {
  const task = {
    id: "task-1",
    prompt: "Count the shelves.",
    done_when: "All forty.",
    title: "Count the shelves.",
    context_mode: "fresh_thread_per_run",
    thread_id: null,
    status: "enabled",
    ...schedule,
  } as unknown as ScheduledTask;

  it("is named for a copy, with the texts that were left as they were", () => {
    const copy = copyOf({ kind: "own", task });
    expect(requestOf(copy, null).body).toMatchObject({
      words_from: { task_id: "task-1", unaltered: ["words", "done"] },
    });
    expect(
      requestOf({ ...copy, words: "Count the crates." }, null).body,
    ).toMatchObject({
      words_from: { task_id: "task-1", unaltered: ["done"] },
    });
    expect(
      requestOf({ ...copy, who: SYNTH_ID, when: "repeats" }, mine).body,
    ).toMatchObject({ words_from: { task_id: "task-1" } });
  });

  it("is not named for words that were typed", () => {
    expect(requestOf(draft(), null).body).not.toHaveProperty("words_from");
  });
});
