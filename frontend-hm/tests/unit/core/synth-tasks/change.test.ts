import { describe, expect, it } from "@rstest/core";

import type { SynthTaskDetail } from "@/core/synth-tasks/api";
import {
  blankTask,
  changeOf,
  copyOf,
  detailsFilled,
  draftOf,
  isOver,
  problems,
  requestOf,
  whenOf,
  withDeadline,
  type Basis,
  type TaskDraft,
} from "@/core/synth-tasks/form";

import { workRecord } from "../../../fixtures/agent-work";
import { SYNTH_ID, synthView } from "../../../fixtures/synth";
import { ownTask, synthTaskDetail } from "../../../fixtures/synth-tasks";

const mine = synthView();
const file = { kind: "space_file" as const, space_id: "home-1", path: "a.csv" };
const hidden = { kind: "unavailable" as const };
const own = (changes: Parameters<typeof ownTask>[0] = {}): Basis => ({
  kind: "own",
  task: ownTask(changes),
});
const timed = (changes: Partial<SynthTaskDetail> = {}): Basis => ({
  kind: "timed",
  task: synthTaskDetail(changes),
});
const work = (changes: Partial<ReturnType<typeof workRecord>> = {}): Basis => ({
  kind: "work",
  record: { ...workRecord(), ...changes },
});
/** What is sent when nothing but `changes` was touched. */
const sent = (basis: Basis, changes: Partial<TaskDraft> = {}, times = false) =>
  changeOf({ ...draftOf(basis), ...changes }, basis, times);
const beside = (basis: Basis, part: TaskDraft["beside"][string]) => {
  const draft = draftOf(basis);
  return { beside: { [draft.who!]: { ...draft.beside[draft.who!], ...part } } };
};

describe("a task that was opened and not touched", () => {
  it.each([
    ["plain", own()],
    ["with a name of its own", own({ own_name: true, title: " Stock " })],
    ["with bounds", own({ goal_objective: "x", max_runs: 3, end_at: "2035" })],
    ["in a conversation", own({ context_mode: "reuse_thread" })],
    ["custom", own({ schedule_spec: { cron: "0 8 * * MON" } })],
    ["every hours", own({ schedule_type: "interval", schedule_spec: {} })],
    ["words with space around", own({ prompt: " Count. \n", done_when: "x " })],
    ["a synth's", timed({ sources: [file, hidden], responsibility: "stock" })],
    ["a synth's with a review", timed({ review_required: true })],
    ["without a time", work({ priority: "high", due_at: "2035-01-01" })],
    ["with files", work({ sources: [file, hidden], responsibility: "stock" })],
  ])("sends nothing: %s", (_name, basis) => {
    expect(sent(basis)).toBeNull();
  });
});

describe("a task that was changed", () => {
  it("sends what differs, and nothing else", () => {
    expect(sent(own(), { words: "Count all." })).toEqual({
      kind: "change-own",
      task: "count",
      body: { prompt: "Count all." },
    });
    expect(sent(own({ done_when: "x" }), { done: " " })?.body).toEqual({
      done_when: null,
    });
    expect(
      sent(own({ own_name: true, title: "Stock" }), { name: " Shelves " })
        ?.body,
    ).toEqual({ title: "Shelves" });
    expect(sent(own(), { same: true, conversation: "chat-1" })?.body).toEqual({
      context_mode: "reuse_thread",
      thread_id: "chat-1",
    });
  });

  it("sends the times only when they were touched", () => {
    const schedule = {
      schedule_type: "cron" as const,
      schedule_spec: { cron: "0 9 * * *" },
      timezone: "Asia/Tokyo",
    };
    // The fields write a schedule in their own way as soon as they are shown.
    expect(sent(own(), { schedule })).toBeNull();
    expect(sent(own(), { schedule }, true)?.body).toEqual(schedule);
    expect(sent(timed(), { schedule }, true)?.body).toEqual({
      ...schedule,
      revision: 4,
    });
  });

  it("names the state of the synth's task it was made from", () => {
    const basis = timed({ success_criteria: "All.", own_name: true });
    expect(
      sent(basis, {
        words: "Count all.",
        done: "",
        name: "Stock",
        ...beside(basis, { files: [file], responsibility: "" }),
      }),
    ).toEqual({
      kind: "change-timed",
      instance: SYNTH_ID,
      task: "count",
      body: {
        objective: "Count all.",
        success_criteria: null,
        sources: [file],
        name: "Stock",
        revision: 4,
      },
    });
  });

  it("takes a due date away and leaves the priority alone", () => {
    const basis = work({ priority: "high", due_at: "2035-01-01T08:00:00Z" });
    expect(sent(basis, { due: null })).toEqual({
      kind: "change-work",
      instance: SYNTH_ID,
      work: workRecord().id,
      body: {
        action: "edit",
        due_at: null,
        expected_revision: 5,
        expected_assignment_revision: 2,
      },
    });
    expect(sent(basis, { done: "" })?.body).toMatchObject({
      success_criteria: "",
    });
    expect(sent(basis, beside(basis, { review: false }))?.body).toMatchObject({
      review_required: false,
    });
  });
});

describe("what is wrong with a change", () => {
  it("is a name that was emptied, where the task has one of its own", () => {
    const basis = own({ own_name: true });
    const draft = { ...draftOf(basis), name: " " };
    expect(problems(draft, null, basis)).toEqual({ name: "empty" });
    expect(draftOf(own({ own_name: false })).name).toBeUndefined();
  });

  it("is a file the person cannot see, as soon as the others are changed", () => {
    const basis = timed({ sources: [file, hidden] });
    expect(problems(draftOf(basis), mine, basis)).toEqual({});
    const fewer = { ...draftOf(basis), ...beside(basis, { files: [hidden] }) };
    expect(problems(fewer, mine, basis)).toEqual({ files: "hidden" });
    const none = { ...draftOf(basis), ...beside(basis, { files: [] }) };
    expect(problems(none, mine, basis)).toEqual({});
  });

  it("is nothing once a file that was taken out is back, wherever it stands", () => {
    const read = { ...file, current_contents: true };
    const basis = timed({ sources: [read, hidden, hidden] });
    const files = [hidden, hidden, file];
    const again = { ...draftOf(basis), ...beside(basis, { files }) };
    expect(problems(again, mine, basis)).toEqual({});
    expect(changeOf(again, basis, false)).toBeNull();
    const less = beside(basis, { files: [hidden, file] });
    expect(problems({ ...again, ...less }, mine, basis)).toEqual({
      files: "hidden",
    });
  });

  it("is not that the synth is paused", () => {
    const paused = synthView({ status: "suspended" });
    expect(problems(draftOf(timed()), paused, timed())).toEqual({});
    expect(problems(draftOf(timed()), undefined, timed())).toEqual({
      who: "gone",
    });
  });
});

it("asks a finished one-time task for a new date", () => {
  const over = own({
    schedule_type: "once",
    schedule_spec: { run_at: "2026-01-01T08:00:00Z" },
    status: "completed",
  });
  expect(isOver(over)).toBe(true);
  expect(isOver(own({ status: "paused" }))).toBe(false);
  expect(draftOf(over)).toMatchObject({
    when: "once",
    schedule: { schedule_type: "once", schedule_spec: {} },
  });
});

describe("a copy", () => {
  it("is a new task with the same content and without the name", () => {
    const basis = timed({
      sources: [file, hidden],
      responsibility: "stock",
      own_name: true,
    });
    const copy = blankTask(copyOf(basis));
    expect(copy.name).toBeUndefined();
    expect(whenOf(copy, mine)).toBe("repeats");
    expect(requestOf(copy, mine)).toMatchObject({
      kind: "timed",
      body: {
        instance_id: SYNTH_ID,
        objective: "Count the shelves",
        sources: [file],
        responsibility: "stock",
        schedule_spec: { cron: "0 8 * * 1" },
      },
    });
  });

  it("answers where the assistant's task answers", () => {
    const same = own({ context_mode: "reuse_thread", thread_id: "chat-1" });
    expect(requestOf(blankTask(copyOf(same)), null).body).toMatchObject({
      context_mode: "reuse_thread",
      thread_id: "chat-1",
    });
  });

  it("of work without a time starts at once and has no due date", () => {
    const copy = copyOf(work({ due_at: "2035-01-01", priority: "high" }));
    expect(copy.due).toBeUndefined();
    expect(requestOf(blankTask(copy), mine).kind).toBe("start");
  });

  it("is not open because the task it was made from is", () => {
    for (const basis of [
      timed({ open_to_everyone: true }),
      work({ open_to_everyone: true }),
    ])
      expect(requestOf(blankTask(copyOf(basis)), mine).body).toMatchObject({
        open_to_everyone: false,
      });
  });
});

describe("files of a conversation", () => {
  const given = { thread_id: "chat-1", paths: ["outputs/a.txt"] };
  const draft = blankTask({
    who: SYNTH_ID,
    when: "now",
    words: "Count.",
    beside: { [SYNTH_ID]: { copied: given } },
  });

  it("go with work that starts at once", () => {
    expect(requestOf(draft, mine).body).toMatchObject({
      conversation_files: given,
    });
    expect(detailsFilled(draft, mine)).toBe(true);
    expect(problems(draft, mine)).toEqual({});
  });

  it("cannot wait for a time", () => {
    expect(problems({ ...draft, when: "once" }, mine)).toEqual({
      files: "now",
    });
    expect(problems({ ...draft, when: "once", who: null }, null)).toEqual({});
  });
});

describe("a deadline behind the words", () => {
  const english = (day: string) => `Deadline: ${day}.`;
  const chinese = (day: string) => `截止时间：${day}。`;
  it.each([
    ["Count", "Friday", english, "Count. Deadline: Friday."],
    ["Count!", "Friday", english, "Count! Deadline: Friday."],
    ["Count", "5 p.m.", english, "Count. Deadline: 5 p.m."],
    ['Say "done."', "Friday", english, 'Say "done." Deadline: Friday.'],
    ["清点货架", "周五", chinese, "清点货架。截止时间：周五。"],
    ["请回复“好”", "周五", chinese, "请回复“好”。截止时间：周五。"],
    ["请回复“好。”", "周五。", chinese, "请回复“好。”截止时间：周五。"],
    ["清点货架（全部）", "周五", chinese, "清点货架（全部）。截止时间：周五。"],
    [" Count ", null, english, "Count"],
  ])("%s, %s", (words, day, sentence, said) => {
    expect(withDeadline(words, day, sentence)).toBe(said);
  });
});
