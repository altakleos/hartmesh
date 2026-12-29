import type {
  ConversationFiles,
  VisibleWorkSource,
  WorkRecord,
} from "@/core/agent-instances/api";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import type { WorkPolicy } from "@/core/agents/types";
import type { CronPreset } from "@/core/scheduled-tasks/cron";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

import type { SynthTaskDetail } from "./api";

/** The most characters a synth takes in one field. */
export const SYNTH_WORDS = 4096;

export type When = "now" | "once" | "repeats";
type Schedule = Pick<
  ScheduledTask,
  "schedule_type" | "schedule_spec" | "timezone"
>;

/** What only one synth has: the files and duties of another mean nothing to it. */
interface Beside {
  /** Of a task that exists already, some can be out of this person's sight. */
  files?: VisibleWorkSource[];
  /** From a conversation with it. They are copied when the work starts. */
  copied?: ConversationFiles;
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
  /** The switch below a shared synth. */
  open?: boolean;
  /** Only for a task with a name that somebody typed. */
  name?: string;
  /** Only for work that has a due date, which can be taken away here. */
  due?: string | null;
  /** Where the words of a new task were taken from. */
  from?: WordsFrom;
}

/** A task, an assignment, a suggestion or a conversation, and its texts. */
export interface WordsFrom {
  source:
    | { task_id: string }
    | { work_id: string; suggestion?: true }
    | { thread_id: string };
  words: string;
  done: string;
}

/** The words of a synth's suggestion on the assignment ``work``. */
export function fromSuggestion(work: string, statement: string): WordsFrom {
  return {
    source: { work_id: work, suggestion: true },
    words: statement,
    done: "",
  };
}

/**
 * The server keeps the age of a text that is the source's, which it compares
 * itself. A text said to be unaltered that it cannot show to be so (the source
 * changed or is gone) counts as old, as do a conversation's words.
 */
function wordsFrom({ from }: TaskDraft, words: string, done: string) {
  if (!from) return {};
  const unaltered = [
    ...(words && words === from.words.trim() ? ["words"] : []),
    ...(done && done === from.done.trim() ? ["done"] : []),
  ];
  return { words_from: { ...from.source, unaltered } };
}

/** What the form changes, as it was when the form opened. */
export type Basis =
  | { kind: "own"; task: ScheduledTask }
  | { kind: "timed"; task: SynthTaskDetail }
  /** Work of a synth that has no time. */
  | { kind: "work"; record: WorkRecord };

/** Whether its only date is used up, so that it needs another one. */
export function isOver(basis: Basis) {
  return (
    basis.kind !== "work" &&
    basis.task.schedule_type === "once" &&
    ["completed", "cancelled", "failed"].includes(basis.task.status)
  );
}

export function draftOf(basis: Basis): TaskDraft {
  if (basis.kind === "work") {
    const { record } = basis;
    return {
      ...blankTask({ who: record.instance_id, when: "now" }),
      words: record.objective,
      done: record.success_criteria,
      beside: {
        [record.instance_id]: {
          files: record.sources,
          responsibility: record.responsibility ?? undefined,
          review: record.review_required,
        },
      },
      open: record.open_to_everyone ?? undefined,
      due: record.due_at ?? undefined,
    };
  }
  const { task } = basis;
  const given = {
    when: task.schedule_type === "once" ? ("once" as const) : "repeats",
    schedule: {
      schedule_type: task.schedule_type,
      schedule_spec: isOver(basis) ? {} : task.schedule_spec,
      timezone: task.timezone,
    },
  } satisfies Partial<TaskDraft>;
  if (basis.kind === "timed")
    return {
      ...blankTask({ ...given, who: basis.task.synth.id }),
      words: basis.task.objective,
      done: basis.task.success_criteria,
      beside: {
        [basis.task.synth.id]: {
          files: basis.task.sources,
          responsibility: basis.task.responsibility ?? undefined,
          review: basis.task.review_required ?? undefined,
        },
      },
      open: basis.task.open_to_everyone ?? undefined,
      name: basis.task.own_name ? basis.task.name : undefined,
    };
  return {
    ...blankTask({ ...given, who: null }),
    words: basis.task.prompt,
    done: basis.task.done_when ?? "",
    same: basis.task.context_mode === "reuse_thread",
    conversation: basis.task.thread_id ?? "",
    name: basis.task.own_name === false ? undefined : basis.task.title,
  };
}

/** What a new task starts with. It is named after its words, is its giver's alone, and nobody promised it for a day. */
export function copyOf(basis: Basis): TaskDraft {
  const draft = draftOf(basis);
  delete draft.open;
  delete draft.name;
  delete draft.due;
  draft.from = {
    source:
      basis.kind === "work"
        ? { work_id: basis.record.id }
        : { task_id: basis.task.id },
    words: draft.words,
    done: draft.done,
  };
  const files = draft.who ? draft.beside[draft.who]?.files : undefined;
  return files
    ? {
        ...draft,
        beside: {
          [draft.who!]: {
            ...draft.beside[draft.who!],
            files: files.filter(({ kind }) => kind !== "unavailable"),
          },
        },
      }
    : draft;
}

/** The words, with a deadline that was mentioned beside them as their last sentence. */
export function withDeadline(
  words: string,
  day: string | null,
  sentence: (day: string) => string,
) {
  const said = words.trim();
  if (!day) return said;
  // What closes a quotation or a bracket belongs to neither language.
  const chinese = /[\u3400-\u9fff。！？][\p{Pe}\p{Pf}"']*$/u.test(said);
  const ended = /[.!?…。！？][\p{Pf}」』"']*$/u.test(said);
  // The day can end as the sentence does.
  const deadline = sentence(day).replace(/([.。])\1$/, "$1");
  return `${said}${ended ? "" : chinese ? "。" : "."}${chinese ? "" : " "}${deadline}`;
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
  name?: "empty";
  /** `hidden`: a change would drop files this person cannot see. `now`: they cannot wait for a time. */
  files?: "hidden" | "now";
}

const same = (one: unknown, other: unknown) =>
  JSON.stringify(one) === JSON.stringify(other);

/** The files as they are sent: without what only the reader is told of them. */
function sourcesOf(files: VisibleWorkSource[] | undefined) {
  return (files ?? []).flatMap((file) =>
    file.kind === "space_file"
      ? [{ kind: file.kind, space_id: file.space_id, path: file.path }]
      : [],
  );
}

/** Their order says nothing, and of a file that cannot be seen only the number is known. */
function sameFiles(
  one: VisibleWorkSource[] | undefined,
  other: VisibleWorkSource[] | undefined,
) {
  const [a, b] = [one, other].map((files) =>
    (files ?? [])
      .map((file) =>
        file.kind === "space_file" ? `${file.space_id}:${file.path}` : "",
      )
      .sort(),
  );
  return same(a, b);
}

function filesOf(basis: Basis) {
  return basis.kind === "own"
    ? []
    : (basis.kind === "work" ? basis.record : basis.task).sources;
}

/** In the order of the form. The schedule finds its own. */
export function problems(
  draft: TaskDraft,
  doer: Doer,
  basis?: Basis,
): Problems {
  // The server counts characters, and an emoji is one there.
  const long = (text: string) =>
    !!doer && [...text.trim()].length > SYNTH_WORDS;
  const found: Problems = {};
  if (!draft.words.trim()) found.words = "empty";
  else if (long(draft.words)) found.words = "long";
  if (draft.name !== undefined && !draft.name.trim()) found.name = "empty";
  if (doer === undefined) found.who = "gone";
  // Whether a paused synth's task can change is for the server to say.
  else if (doer && !basis) {
    if (doer.owner_id === null) found.who = "ownerless";
    else if (doer.status !== "active") found.who = "paused";
  }
  if (long(draft.done)) found.done = "long";
  if (doer === null && draft.same && !draft.conversation)
    found.conversation = "empty";
  const beside = doer ? draft.beside[doer.id] : undefined;
  if (beside?.copied && whenOf(draft, doer) !== "now") found.files = "now";
  if (
    basis &&
    beside?.files?.some(({ kind }) => kind === "unavailable") &&
    !sameFiles(beside.files, filesOf(basis))
  )
    found.files = "hidden";
  return found;
}

export function detailsFilled(draft: TaskDraft, doer: Doer) {
  const beside = doer ? draft.beside[doer.id] : undefined;
  return (
    !!draft.done.trim() ||
    (doer === null && draft.same) ||
    !!beside?.files?.length ||
    !!beside?.copied ||
    !!beside?.responsibility ||
    beside?.review !== undefined
  );
}

export type TaskRequest =
  | { kind: "own"; body: Record<string, unknown> }
  | { kind: "start"; instance: string; body: Record<string, unknown> }
  | { kind: "timed"; body: Record<string, unknown> }
  | { kind: "change-own"; task: string; body: Record<string, unknown> }
  | {
      kind: "change-timed";
      instance: string;
      task: string;
      body: Record<string, unknown> & { revision: number };
    }
  | {
      kind: "change-work";
      instance: string;
      work: string;
      body: Record<string, unknown> & {
        action: "edit";
        expected_revision: number;
        expected_assignment_revision: number;
      };
    };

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
        ...wordsFrom(draft, words, done),
      },
    };
  const beside = draft.beside[doer.id];
  // Until the brief was read, the server says whether it still names this one.
  const duty =
    policy == null ||
    policy.responsibilities?.some(({ key }) => key === beside?.responsibility);
  const body = {
    objective: words,
    ...wordsFrom(draft, words, done),
    responsibility:
      duty && beside?.responsibility ? beside.responsibility : null,
    sources: sourcesOf(beside?.files),
    ...(doer.sharing === "shared" ? { open_to_everyone: !!draft.open } : {}),
    // Left out, it is as the brief says.
    ...(reviewIsOpen(draft, doer, policy)
      ? { review_required: reviewed(draft, doer, policy) }
      : {}),
  };
  return whenOf(draft, doer) === "now"
    ? {
        kind: "start",
        instance: doer.id,
        body: {
          ...body,
          success_criteria: done,
          ...(beside?.copied ? { conversation_files: beside.copied } : {}),
        },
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

/**
 * What is sent to change a task, or null when nothing is. Only what differs:
 * so a task that was opened and saved is the same as before, and what somebody
 * else changed meanwhile stays.
 *
 * `times` says whether the schedule was touched. Its fields write the same
 * one in their own way, which would look like a change.
 */
export function changeOf(
  draft: TaskDraft,
  basis: Basis,
  times: boolean,
): TaskRequest | null {
  const before = draftOf(basis);
  const body: Record<string, unknown> = {};
  const words = draft.words.trim();
  const done = draft.done.trim();
  const reworded = words !== before.words.trim();
  const ended = done !== before.done.trim();
  const named = draft.name !== undefined && draft.name !== before.name;
  if (basis.kind === "own") {
    if (reworded) body.prompt = words;
    if (ended) body.done_when = done || null;
    if (named) body.title = draft.name!.trim();
    if (
      draft.same !== before.same ||
      (draft.same && draft.conversation !== before.conversation)
    )
      Object.assign(body, {
        context_mode: draft.same ? "reuse_thread" : "fresh_thread_per_run",
        thread_id: draft.same ? draft.conversation : null,
      });
    if (times) Object.assign(body, draft.schedule);
    return Object.keys(body).length
      ? { kind: "change-own", task: basis.task.id, body }
      : null;
  }
  const instance = before.who!;
  const was = before.beside[instance]!;
  const now = draft.beside[instance] ?? {};
  if (reworded) body.objective = words;
  if (ended)
    body.success_criteria = done || (basis.kind === "timed" ? null : "");
  if (!sameFiles(now.files, was.files)) body.sources = sourcesOf(now.files);
  if ((now.responsibility ?? "") !== (was.responsibility ?? ""))
    // eslint-disable-next-line @typescript-eslint/prefer-nullish-coalescing -- An empty choice is none.
    body.responsibility = now.responsibility || null;
  if (now.review !== was.review) body.review_required = now.review;
  if (basis.kind === "timed") {
    if (named) body.name = draft.name!.trim();
    if (times) Object.assign(body, draft.schedule);
  } else if (draft.due !== before.due) body.due_at = draft.due;
  if (!Object.keys(body).length) return null;
  return basis.kind === "timed"
    ? {
        kind: "change-timed",
        instance,
        task: basis.task.id,
        body: { ...body, revision: basis.task.revision },
      }
    : {
        kind: "change-work",
        instance,
        work: basis.record.id,
        body: {
          ...body,
          action: "edit",
          expected_revision: basis.record.revision,
          expected_assignment_revision: basis.record.assignment_revision,
        },
      };
}
