/**
 * Client state for the records described in `backend/docs/CHAT_MODEL_CHOICE.md`.
 *
 * Unsaved selections live in memory until the page is closed. They override
 * server responses, which keeps button and message consistent. Local storage
 * receives just one flag, set after the import.
 */
import type { QueryClient } from "@tanstack/react-query";

import {
  THREAD_MODEL_KEY_PREFIX,
  safeLocalStorage,
} from "@/core/settings/local";
import {
  getBaseSettingsSnapshot,
  getThreadModelSnapshot,
} from "@/core/settings/store";
import {
  modelSupportsThinking,
  type ChatMode,
} from "@/core/threads/run-context";

import { saveChoice, type Choice, type KeptChoice } from "./chat-choice-api";
import { defaultRow, shownModel } from "./pick";
import type { Model } from "./types";

export const NOTHING: Choice = { model_name: null, mode: null };

export function sameChoice(one: Choice, other: Choice): boolean {
  return one.model_name === other.model_name && one.mode === other.mode;
}

/** The usual thinking time is no choice. */
export function chosenMode(mode: ChatMode | undefined): Choice["mode"] {
  return mode === undefined || mode === "pro" ? null : mode;
}

/**
 * What a run and the composer are given. Not known: neither a model nor a
 * thinking time, which makes the server resolve them. `model_choice` is always
 * present and controls what gets recorded.
 */
export interface ChoiceContext {
  model_name: string | undefined;
  mode: ChatMode | undefined;
  model_choice: Partial<Choice> & {
    /** The person's own word, which the server doesn't have yet. */
    chosen?: true;
  };
}

export function choiceContext(choice: Choice, chosen = false): ChoiceContext {
  return {
    model_name: choice.model_name ?? undefined,
    mode: choice.mode ?? "pro",
    model_choice: { ...choice, ...(chosen ? { chosen } : {}) },
  };
}

// ── not saved yet ───────────────────────────────────────────────────────────

export type Held =
  | {
      choice: Choice;
      /** `draft`: for a chat that has no message yet; its first message brings it along. */
      state: "draft" | "saving" | "failed";
    }
  | {
      /** The server has taken a message and keeps what it went with. Null: only the server knows what that is. */
      choice: Choice | null;
      state: "sent";
      /** Somebody chose it here. */
      own: boolean;
      at: number;
    };

const held = new Map<string, Held>();
const lines = new Map<string, Promise<void>>();
const listeners = new Set<() => void>();

/** `chat` null: what new chats start with. */
export function choiceKey(account: string, chat: string | null) {
  return ["model-choice", account, chat ?? ""] as const;
}

function idOf(account: string, chat: string | null): string {
  return JSON.stringify([account, chat]);
}

function put(id: string, next: Held | undefined) {
  if (next) held.set(id, next);
  else if (!held.delete(id)) return;
  for (const listener of listeners) listener();
}

export function subscribeToHeld(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getHeld(
  account: string,
  chat: string | null,
): Held | undefined {
  return held.get(idOf(account, chat));
}

export function holdDraft(account: string, chat: string, choice: Choice) {
  put(idOf(account, chat), { choice, state: "draft" });
}

/** Hold what a message went with until the server is seen to keep it. */
export function holdSent(
  account: string,
  chat: string,
  choice: Choice | null,
  own: boolean,
) {
  put(idOf(account, chat), { choice, state: "sent", own, at: Date.now() });
}

/** The server was not seen to keep what somebody chose: say so, and leave it to them to try again. */
export function giveUpSent(
  account: string,
  chat: string,
  choice: Choice,
  one: Held,
) {
  if (getHeld(account, chat) === one)
    put(idOf(account, chat), { choice, state: "failed" });
}

export function dropHeld(account: string, chat: string, one: Held) {
  if (getHeld(account, chat) === one) put(idOf(account, chat), undefined);
}

/** Leaving a chat that never got a message drops what was chosen for it. */
export function dropDraft(account: string, chat: string) {
  if (getHeld(account, chat)?.state === "draft")
    put(idOf(account, chat), undefined);
}

/** Save in the order of choosing; only the last choice counts. */
export function save(
  client: QueryClient,
  account: string,
  chat: string | null,
  choice: Choice,
): Promise<void> {
  const id = idOf(account, chat);
  const mine: Held = { choice, state: "saving" };
  put(id, mine);
  const line = (lines.get(id) ?? Promise.resolve()).then(async () => {
    if (held.get(id) !== mine) return;
    try {
      const answer = await saveChoice(chat, choice);
      if (held.get(id) !== mine) return;
      const queryKey = choiceKey(account, chat);
      // An answer read before this save must not come back over it.
      await client.cancelQueries({ queryKey });
      client.setQueryData<KeptChoice>(queryKey, answer);
      if (held.get(id) === mine) put(id, undefined);
    } catch {
      if (held.get(id) === mine) put(id, { choice, state: "failed" });
    }
  });
  lines.set(id, line);
  return line;
}

// ── what this browser kept before ───────────────────────────────────────────

const HANDED_OVER_PREFIX = "deerflow.model-choice.handed-over.";
// The most that the server takes at once, and the longest name it takes.
const MAX_CHATS = 20_000;
const MAX_NAME = 255;

export function hasHandedOver(account: string): boolean {
  return safeLocalStorage.getItem(HANDED_OVER_PREFIX + account) !== null;
}

export function markHandedOver(account: string) {
  safeLocalStorage.setItem(HANDED_OVER_PREFIX + account, "1");
}

function aName(name: string | null | undefined): name is string {
  return (
    !!name &&
    name.trim() !== "" &&
    name.length <= MAX_NAME &&
    !/\p{C}/u.test(name)
  );
}

/**
 * The browser's global values. The default is spelled out, because it used to
 * override the fixed model of an agent. A "flash" filled in by the page for a
 * model without thinking times is dropped; if the models haven't loaded, the
 * server does that.
 */
export function generalFromBrowser(models: readonly Model[]): Choice {
  const { model_name, mode } = getBaseSettingsSnapshot().context;
  const own =
    mode === "flash" &&
    models.length > 0 &&
    !modelSupportsThinking(shownModel(models, model_name));
  return {
    model_name: aName(model_name) ? model_name : null,
    mode: own ? null : chosenMode(mode),
  };
}

/** The same for chats that begin: there the default needs no name. */
export function newChatsFromBrowser(models: readonly Model[]): Choice {
  const general = generalFromBrowser(models);
  return general.model_name === defaultRow(models)?.name
    ? { ...general, model_name: null }
    : general;
}

export function chatsFromBrowser(): Record<string, string> {
  const chats: Record<string, string> = {};
  if (typeof window === "undefined") return chats;
  try {
    const { localStorage } = window;
    let found = 0;
    for (let at = 0; at < localStorage.length && found < MAX_CHATS; at += 1) {
      const key = localStorage.key(at);
      if (!key?.startsWith(THREAD_MODEL_KEY_PREFIX)) continue;
      const name = localStorage.getItem(key);
      if (!aName(name)) continue;
      chats[key.slice(THREAD_MODEL_KEY_PREFIX.length)] = name;
      found += 1;
    }
  } catch {
    // Storage that can't be read has nothing to hand over.
  }
  return chats;
}

/** What this browser would send for the chat, for as long as it could not hand it over. */
export function choiceFromBrowser(
  chat: string,
  models: readonly Model[],
): Choice {
  const general = generalFromBrowser(models);
  const name = getThreadModelSnapshot(chat);
  return aName(name) ? { ...general, model_name: name } : general;
}
