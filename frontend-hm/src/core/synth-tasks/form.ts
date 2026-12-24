import type { WorkSource } from "@/core/agent-instances/api";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import type { CronPreset } from "@/core/scheduled-tasks/cron";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

/** The most characters a synth takes in one field. */
export const SYNTH_WORDS = 4096;

export type When = "now" | "once" | "repeats";
type Schedule = Pick<
  ScheduledTask,
  "schedule_type" | "schedule_spec" | "timezone"
>;

/** What only one synth has: the files and duties of another mean nothing to it. */
interface Beside {
  files?: WorkSource[];
  responsibility?: string;
  review?: boolean;
}

/**
 * All that was typed and chosen, also what the present choice of `who` does
 * not use. It is read through the functions below, so choosing somebody else
 * and going back loses nothing.
 */
export interface TaskDraft {
  words: string;
  /** Null is the assistant. */
  who: string | null;
  when: When;
  schedule: Schedule;
  done: string;
  beside: Record<string, Beside>;
  same: boolean;
  conversation: string;
}

/** Null is the assistant, undefined a synth that is not there for this person any more. */
export type Doer = SynthView | null | undefined;

export function blankTask({
  conversation,
  ...start
}: Partial<TaskDraft> & Pick<TaskDraft, "who" | "when">): TaskDraft {
  return {
    words: "",
    schedule: {
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * 1" },
      timezone: "",
    },
    done: "",
    beside: {},
    same: !!conversation,
    conversation: conversation ?? "",
    ...start,
  };
}

export function whenChoices(doer: Doer): When[] {
  if (!doer) return ["once", "repeats"];
  return isOwner(doer) ? ["now", "once", "repeats"] : [];
}

export function whenOf(draft: TaskDraft, doer: Doer): When {
  const choices = whenChoices(doer);
  if (!choices.length) return "now";
  return choices.includes(draft.when) ? draft.when : "repeats";
}

export function allowedPreset(
  preset: CronPreset | "interval",
  dailyAtMost: boolean,
) {
  return dailyAtMost && ["hourly", "custom", "interval"].includes(preset)
    ? "daily"
    : preset;
}

export function reviewIsOpen(
  draft: TaskDraft,
  doer: Doer,
  policy?: WorkPolicy | null,
) {
  return (
    !!doer &&
    isOwner(doer) &&
    whenOf(draft, doer) !== "repeats" &&
    policy?.review_required === false
  );
}

/** Whether somebody has to look at the result before the task counts as done. */
export function reviewed(
  draft: TaskDraft,
  doer: Doer,
  policy?: WorkPolicy | null,
) {
  if (!doer || whenOf(draft, doer) === "repeats") return false;
  return reviewIsOpen(draft, doer, policy)
    ? (draft.beside[doer.id]?.review ?? false)
    : (policy?.review_required ?? true);
}

export interface Problems {
  words?: "empty" | "long";
  who?: "paused" | "ownerless" | "gone";
  done?: "long";
  conversation?: "empty";
}

/** In the order of the form. The schedule finds its own. */
export function problems(draft: TaskDraft, doer: Doer): Problems {
  // The server counts characters, and an emoji is one there.
  const long = (text: string) =>
    !!doer && [...text.trim()].length > SYNTH_WORDS;
  const found: Problems = {};
  if (!draft.words.trim()) found.words = "empty";
  else if (long(draft.words)) found.words = "long";
  if (doer === undefined) found.who = "gone";
  else if (doer?.owner_id === null) found.who = "ownerless";
  else if (doer && doer.status !== "active") found.who = "paused";
  if (long(draft.done)) found.done = "long";
  if (doer === null && draft.same && !draft.conversation)
    found.conversation = "empty";
  return found;
}

export function detailsFilled(draft: TaskDraft, doer: Doer) {
  const beside = doer ? draft.beside[doer.id] : undefined;
  return (
    !!draft.done.trim() ||
    (doer === null && draft.same) ||
    !!beside?.files?.length ||
    !!beside?.responsibility ||
    beside?.review !== undefined
  );
}

export type TaskRequest =
  | { kind: "own"; body: Record<string, unknown> }
  | { kind: "start"; instance: string; body: Record<string, unknown> }
  | { kind: "timed"; body: Record<string, unknown> };

export function requestOf(
  draft: TaskDraft,
  doer: SynthView | null,
  policy?: WorkPolicy | null,
): TaskRequest {
  const words = draft.words.trim();
  const done = draft.done.trim();
  if (!doer)
    return {
      kind: "own",
      body: {
        prompt: words,
        done_when: done || null,
        context_mode: draft.same ? "reuse_thread" : "fresh_thread_per_run",
        thread_id: draft.same ? draft.conversation : null,
        ...draft.schedule,
      },
    };
  const beside = draft.beside[doer.id];
  const duty = policy?.responsibilities?.some(
    ({ key }) => key === beside?.responsibility,
  );
  const body = {
    objective: words,
    responsibility: duty ? beside?.responsibility : null,
    sources: beside?.files ?? [],
    // Left out, it is as the brief says.
    ...(reviewIsOpen(draft, doer, policy)
      ? { review_required: reviewed(draft, doer, policy) }
      : {}),
  };
  return whenOf(draft, doer) === "now"
    ? {
        kind: "start",
        instance: doer.id,
        body: { ...body, success_criteria: done },
      }
    : {
        kind: "timed",
        body: {
          ...body,
          instance_id: doer.id,
          success_criteria: done || null,
          ...draft.schedule,
        },
      };
}
