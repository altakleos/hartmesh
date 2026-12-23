import type { Message } from "@langchain/langgraph-sdk";

import { getMessageRunId } from "../messages/run-duration";
import { getToolCalls } from "../messages/tool-calls";
import { normalizeTokenUsage } from "../messages/usage";
import { isOpeningHuman } from "../threads/run-inputs";

import type { Subtask } from "./types";

type TaskStartedEvent = {
  type: "task_started";
  task_id: string;
  model_name?: unknown;
};

type TaskRunningEvent = {
  type: "task_running";
  task_id: string;
  model_name?: unknown;
  usage?: unknown;
};

/** Live events and step history identify a task by its run and provider call id. */
export function liveSubtaskKey(
  runId: string | null | undefined,
  taskId: string,
) {
  return JSON.stringify(["live", runId, taskId]);
}

/** A card's own state belongs to the message that dispatched the task. */
export function subtaskDispatchKey(
  messageId: string | number | undefined,
  taskId: string,
) {
  return JSON.stringify(["dispatch", messageId, taskId]);
}

/**
 * The run behind each dispatch, by message id.
 *
 * A streamed dispatch names no run until history is read again, which can be
 * after its reply has moved on or ended. While a run is live it owns the
 * dispatches of the latest turn. Pass the previous result as `known`: the run
 * that streamed a dispatch stays its run when another one starts.
 */
export function subtaskDispatchRuns(
  messages: readonly Message[],
  liveRunId?: string,
  known: ReadonlyMap<string, string> = new Map(),
): ReadonlyMap<string, string> {
  const runs = new Map(known);
  let latestTurn = true;
  for (const message of [...messages].reverse()) {
    if (isOpeningHuman(message)) latestTurn = false;
    if (message.type !== "ai" || !message.id) continue;
    if (!getToolCalls(message).some(({ name }) => name === "task")) continue;
    const named = getMessageRunId(message) ?? message.additional_kwargs?.run_id;
    const runId =
      typeof named === "string"
        ? named
        : (runs.get(message.id) ?? (latestTurn ? liveRunId : undefined));
    if (runId) runs.set(message.id, runId);
  }
  return runs;
}

/**
 * The dispatches whose live events and step history could be another task's.
 * A provider can reuse a call id within a run, and neither source says more
 * than the run and that id. A dispatch whose run is not known yet may share it
 * with any other in its turn.
 */
export function sharedSubtaskDispatches(
  messages: readonly Message[],
  runs: ReadonlyMap<string, string>,
): ReadonlySet<string> {
  const dispatches: { key: string; inRun?: string; inTurn: string }[] = [];
  const counts = new Map<string, number>();
  const uncertain = new Set<string>();
  const count = (scope: string) =>
    counts.set(scope, (counts.get(scope) ?? 0) + 1);
  let turn = 0;
  for (const message of messages) {
    if (isOpeningHuman(message)) turn++;
    if (message.type !== "ai") continue;
    const runId = runs.get(message.id ?? "");
    for (const call of getToolCalls(message)) {
      if (call.name !== "task" || !call.id) continue;
      const inRun = runId ? JSON.stringify(["run", runId, call.id]) : undefined;
      const inTurn = JSON.stringify(["turn", turn, call.id]);
      if (inRun) count(inRun);
      else uncertain.add(inTurn);
      count(inTurn);
      dispatches.push({
        key: subtaskDispatchKey(message.id, call.id),
        inRun,
        inTurn,
      });
    }
  }
  const isShared = (scope = "") => (counts.get(scope) ?? 0) > 1;
  return new Set(
    dispatches
      .filter(
        ({ inRun, inTurn }) =>
          isShared(inRun) || (uncertain.has(inTurn) && isShared(inTurn)),
      )
      .map(({ key }) => key),
  );
}

/** Convert an additive task lifecycle event into a task-state update. */
export function taskEventToSubtaskUpdate(
  event: unknown,
): (Partial<Subtask> & { id: string }) | null {
  if (!isRecord(event)) {
    return null;
  }

  const taskId = event.task_id;
  if (typeof taskId !== "string" || !taskId.trim()) {
    return null;
  }

  if (event.type === "task_started") {
    const started = event as TaskStartedEvent;
    const modelName =
      typeof started.model_name === "string" && started.model_name.trim()
        ? started.model_name.trim()
        : undefined;
    return {
      id: taskId,
      ...(modelName ? { modelName } : {}),
    };
  }

  if (event.type === "task_running") {
    const running = event as TaskRunningEvent;
    const usage = normalizeTokenUsage(running.usage);
    const modelName = normalizeModelName(running.model_name);
    return usage || modelName
      ? {
          id: taskId,
          ...(modelName ? { modelName } : {}),
          ...(usage ? { usage } : {}),
        }
      : null;
  }

  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function normalizeModelName(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}
