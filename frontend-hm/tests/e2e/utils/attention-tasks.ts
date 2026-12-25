import type { Page } from "@playwright/test";

import type {
  AttentionEntry,
  TaskEntry,
} from "../../../src/core/attention/entries";
import { workRecord } from "../../fixtures/agent-work";
import { synthDetail } from "../../fixtures/synth";
import {
  newestFirst,
  questionEntry,
  SYNTH,
  synthTask,
  taskEntry,
} from "../../fixtures/synth-tasks";

import { prepareAttention } from "./attention";

const DAY = 86_400_000;
export const PIECE = "c".repeat(32);
export const ago = (days: number) =>
  new Date(Date.now() - days * DAY).toISOString();
const waits = (entry: AttentionEntry) =>
  entry.kind === "request"
    ? entry.request.state === "pending" || !!entry.to_resume
    : entry.waits;

/** Attention with what a synth's repeating task came to, beside a question and a result to review. */
export async function prepareTaskAttention(page: Page) {
  await prepareAttention(page, 0);
  const state = {
    entries: [
      questionEntry({
        id: "1".repeat(32),
        question: "Two shelves have the same number. Which one should I keep?",
        updated_at: ago(1),
      }),
      questionEntry({
        id: "2".repeat(32),
        work_id: "9".repeat(32),
        purpose: "review",
        work_objective: "Compare the two label printers",
        updated_at: ago(1.01),
      }),
      taskEntry({ at: ago(1.02) }),
    ] as AttentionEntry[],
    opened: [] as string[],
  };
  const synth = synthDetail({
    id: SYNTH,
    name: "Stock keeper",
    owner_id: "default",
    access: "owner",
  });
  const report = {
    id: "e".repeat(32),
    statement: "All 40 shelves are counted.",
    evidence_revision: 1,
    sources: [],
  };
  const piece = {
    ...workRecord(),
    id: PIECE,
    instance_id: SYNTH,
    creator_id: "default",
    objective: "Count the shelves",
    review_required: false,
    status: "completed",
    review_state: "reported",
    outcome: report,
    attempt: {
      ...workRecord().attempt!,
      id: "d".repeat(32),
      status: "succeeded",
    },
  };
  const failed = { ...piece, status: "open", review_state: "none" };
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
        },
        storage_spaces: { enabled: true },
        synth_tasks: true,
      },
    }),
  );
  await page.route("**/api/attention?**", (route) => {
    const view = new URL(route.request().url()).searchParams.get("view");
    const all = newestFirst(state.entries);
    return route.fulfill({
      json: {
        entries:
          view === "all" ? all : view === "pending" ? all.filter(waits) : [],
        counts: { pending: all.filter(waits).length, answered: 0 },
        next_cursor: null,
      },
    });
  });
  const newest = () =>
    newestFirst(state.entries).find(
      (entry): entry is TaskEntry => entry.kind !== "request",
    );
  const task = () =>
    synthTask({
      synth: { ...synthTask().synth, owner_id: "default" },
      key: newest()?.key ?? null,
      work_id: newest()?.work_id ?? null,
    });
  await page.route("**/api/synth-tasks/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/opened")) {
      const { key } = route.request().postDataJSON() as { key: string };
      state.opened.push(key);
      state.entries = state.entries.map((entry) =>
        entry.kind !== "request" && entry.key === key
          ? { ...entry, waits: false }
          : entry,
      );
      return route.fulfill({ json: { id: "count", waits: false } });
    }
    if (path.endsWith("/earlier")) {
      const times = state.entries.flatMap((entry) =>
        entry.kind === "request"
          ? []
          : [
              {
                id: entry.time_id,
                key: entry.key,
                at: entry.at,
                state: entry.state,
              },
            ],
      );
      return route.fulfill({ json: { times, next_cursor: null } });
    }
    return route.fulfill({ json: task() });
  });
  await page.route(`**/api/agent-instances/${SYNTH}**`, (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith(SYNTH)) return route.fulfill({ json: synth });
    const unfinished = newest()?.kind === "unfinished";
    if (path.endsWith("/tasks"))
      return route.fulfill({ json: { tasks: [task()] } });
    if (path.endsWith("/history"))
      return route.fulfill({
        json: {
          events: unfinished
            ? []
            : [
                {
                  id: "1",
                  revision: 5,
                  action: "attempt_settled",
                  actor_id: "default",
                  created_at: newest()?.at,
                  record: piece,
                  report: { attempt_id: piece.attempt.id },
                },
              ],
          has_more: false,
        },
      });
    if (path.endsWith(`/work/${PIECE}`))
      return route.fulfill({
        json: unfinished
          ? {
              ...failed,
              outcome: null,
              attempt: { ...failed.attempt, status: "failed" },
            }
          : piece,
      });
    return route.fallback();
  });
  return state;
}
