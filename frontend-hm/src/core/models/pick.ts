/**
 * Model choice. Settings hold a model name only when someone
 * chose one; the field never saves what it merely shows, so the server's
 * default keeps applying to anyone who never chose, even once it changes.
 * Main composer and side chat use this module alike.
 */
import type { ChatModelsTranslations } from "@/core/i18n/locales/chat-models-en";
import { safeLocalStorage } from "@/core/settings/local";
import {
  adoptLegacyPicks,
  getBaseSettingsSnapshot,
  getThreadModelSnapshot,
  updateThreadSettings,
} from "@/core/settings/store";
import {
  resolveChatMode,
  type ChatMode,
  type ReasoningEffort,
} from "@/core/threads/run-context";

import type { Model } from "./types";

/** Written once the names older versions stored have been adopted. */
export const MODEL_PICKS_MARKER_KEY = "deerflow.model-pick.adopted";

type Row = Pick<Model, "name" | "default">;

/** The row the server marks as this reader's default; never inferred. */
export function defaultRow<T extends Row>(models: readonly T[]): T | undefined {
  return models.find((model) => model.default === true);
}

export function canAnswer(model: Pick<Model, "answering">): boolean {
  return model.answering !== false;
}

/** A row as the menu names it: its name, then its marks; a lone row has none. */
export function modelOptionLabel(
  model: Pick<Model, "display_name" | "default" | "answering">,
  models: readonly unknown[],
  copy: ChatModelsTranslations,
): string {
  if (models.length < 2) return model.display_name;
  return copy.option(model.display_name, [
    ...(model.default === true ? [copy.defaultMark] : []),
    ...(canAnswer(model) ? [] : [copy.notAnsweringMark]),
  ]);
}

/** Text below the field, or null; it needs a silent displayed row plus some row that works. */
export function notAnsweringLine(
  models: readonly Pick<Model, "answering">[],
  shown: Pick<Model, "display_name" | "answering"> | undefined,
  copy: ChatModelsTranslations,
): string | null {
  if (!shown || canAnswer(shown) || !models.some(canAnswer)) return null;
  return copy.notAnsweringLine(shown.display_name);
}

function listedRow<T extends Row>(
  models: readonly T[],
  name: string | null | undefined,
) {
  return name ? models.find((model) => model.name === name) : undefined;
}

/** The row that answers with no choice, when known: agent model, else flagged row. */
function rowWithoutPick<T extends Row>(
  models: readonly T[],
  agentModel?: string | null,
) {
  return listedRow(models, agentModel) ?? defaultRow(models);
}

/** Displayed row: choice, agent model, flagged row, row one, in that order. */
export function shownModel<T extends Row>(
  models: readonly T[],
  pick: string | undefined,
  agentModel?: string | null,
): T | undefined {
  return (
    listedRow(models, pick) ?? rowWithoutPick(models, agentModel) ?? models[0]
  );
}

/** The conversation's pick, else the global one. */
export function readPick(threadId: string): string | undefined {
  return (
    getThreadModelSnapshot(threadId) ??
    getBaseSettingsSnapshot().context.model_name ??
    undefined
  );
}

/**
 * Save a choice, except that choosing the row that answers with no choice
 * (an agent's own model when listed, otherwise the flagged row) clears it.
 */
export function pickModel(
  threadId: string,
  name: string,
  models: readonly Model[],
  agentModel?: string | null,
) {
  updateThreadSettings(threadId, "context", {
    model_name: pickedName(models, name, agentModel),
  });
}

/** The name to keep for a choice, or undefined for the row that answers without one. */
export function pickedName(
  models: readonly Model[],
  name: string,
  agentModel?: string | null,
): string | undefined {
  return rowWithoutPick(models, agentModel)?.name === name ? undefined : name;
}

/** A settings write that is not a pick must carry no model name. */
export function withoutPick<T extends object>(context: T): T {
  const rest = { ...context } as T & { model_name?: unknown };
  delete rest.model_name;
  return rest;
}

/** What a run is sent: the pick, if any; mode follows the row shown. */
export function runModelContext(
  pick: string | undefined,
  shown: Model | undefined,
  mode: ChatMode | undefined,
  reasoning_effort: ReasoningEffort | undefined,
): {
  model_name?: string;
  mode: ChatMode;
  reasoning_effort: ReasoningEffort | undefined;
} {
  return {
    ...(pick ? { model_name: pick } : {}),
    mode: resolveChatMode(mode, shown),
    reasoning_effort,
  };
}

/**
 * Older versions saved whatever the field showed, in keys they still write
 * from a tab left open. One time, once a list flagging its default arrives,
 * their names become picks in this module's keys, except a name matching the
 * flagged row; the older keys are left alone.
 */
export function adoptStoredPicks(models: readonly Model[]) {
  if (safeLocalStorage.getItem(MODEL_PICKS_MARKER_KEY) !== null) return;
  // A list that says nothing about defaults cannot tell a pick; wait for one.
  if (!models.some((model) => typeof model.default === "boolean")) return;
  adoptLegacyPicks(defaultRow(models)?.name);
  safeLocalStorage.setItem(MODEL_PICKS_MARKER_KEY, "1");
}
