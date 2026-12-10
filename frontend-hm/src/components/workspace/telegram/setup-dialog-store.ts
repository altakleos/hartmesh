"use client";

import { useSyncExternalStore } from "react";

import { safeLocalStorage } from "@/core/settings/local";
import type { Connect } from "@/core/telegram-bots/api";
import {
  type AgentTarget,
  telegramTargetOf,
} from "@/core/telegram-bots/web-pages";

interface TelegramPageState {
  /** The target whose set-up dialog is open. */
  setup: AgentTarget | null;
  opener: HTMLElement | null;
  /** The connect addresses this page received; only a `Connect` holds a code. */
  connects: ReadonlyMap<string, Connect>;
  /** Links that are the answer to a pasted token of another bot. */
  replaced: ReadonlySet<string>;
  /** The settings block takes the focus when it next appears. */
  focusSettings: boolean;
}

const listeners = new Set<() => void>();
const EMPTY: TelegramPageState = {
  setup: null,
  opener: null,
  connects: new Map(),
  replaced: new Set(),
  focusSettings: false,
};
let state = EMPTY;
let connectEpoch = 0;

function update(next: Partial<TelegramPageState>) {
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useTelegramPageState(): TelegramPageState {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => EMPTY,
  );
}

const SETUP_PARAM = "telegram_setup";
const HISTORY_KEY = "telegramSetup";
let closingSetup = false;

export function telegramHistoryState(): Record<string, unknown> {
  const history = { ...window.history.state };
  // Next reattaches its own fields while updating the active search params.
  delete history.__NA;
  delete history._N;
  delete history.__PRIVATE_NEXTJS_INTERNALS_TREE;
  return history;
}

export function openTelegramSetup(
  target: AgentTarget,
  opener?: HTMLElement | null,
) {
  const url = new URL(window.location.href);
  const layerIsOpen = url.searchParams.has(SETUP_PARAM) && state.setup !== null;
  const history = telegramHistoryState();
  url.searchParams.set("telegram", telegramTargetOf(target));
  url.searchParams.set(SETUP_PARAM, "1");
  if (layerIsOpen) window.history.replaceState(history, "", url);
  else window.history.pushState({ ...history, [HISTORY_KEY]: true }, "", url);
  update({
    setup: target,
    opener:
      state.opener ??
      opener ??
      (document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null),
  });
}

export function restoreTelegramSetup(target: AgentTarget) {
  if (closingSetup) return;
  if (
    !state.setup ||
    telegramTargetOf(state.setup) !== telegramTargetOf(target)
  ) {
    update({ setup: target, opener: null });
  }
}

export function closeTelegramSetup(after?: () => void) {
  const url = new URL(window.location.href);
  const history = telegramHistoryState();
  update({ setup: null, opener: null });
  if (url.searchParams.has(SETUP_PARAM) && history?.[HISTORY_KEY] === true) {
    closingSetup = true;
    window.addEventListener(
      "popstate",
      () => {
        closingSetup = false;
        after?.();
      },
      { once: true },
    );
    window.history.back();
    return;
  }
  url.searchParams.delete("telegram");
  url.searchParams.delete(SETUP_PARAM);
  window.history.replaceState(history, "", url);
  after?.();
}

export function retireTelegramSetup() {
  if (state.setup) update({ setup: null, opener: null });
}

function stepStorageKey(account: string, target: AgentTarget) {
  return `telegram-setup:${JSON.stringify([account, telegramTargetOf(target)])}`;
}

export function telegramSetupAfterBotFather(
  account: string,
  target: AgentTarget,
) {
  return safeLocalStorage.getItem(stepStorageKey(account, target)) === "token";
}

export function rememberTelegramSetup(
  account: string,
  target: AgentTarget,
  remember: boolean,
) {
  const key = stepStorageKey(account, target);
  if (remember) safeLocalStorage.setItem(key, "token");
  else safeLocalStorage.removeItem(key);
}

export function requestTelegramSettingsFocus() {
  update({ focusSettings: true });
}

export function settleTelegramSettingsFocus() {
  update({ focusSettings: false });
}

export function telegramConnectEpoch(): number {
  return connectEpoch;
}

/** False for an answer to a request made before Disconnect all: its address is dead. */
export function holdTelegramConnect(
  linkId: string,
  connect: Connect,
  epoch: number,
): boolean {
  if (epoch !== connectEpoch) {
    return false;
  }
  update({ connects: new Map(state.connects).set(linkId, connect) });
  return true;
}

export function markTelegramReplaced(linkId: string) {
  update({ replaced: new Set(state.replaced).add(linkId) });
}

/** The next connect of this link is not an answer to a pasted token. */
export function forgetTelegramReplaced(linkId: string) {
  const replaced = new Set(state.replaced);
  replaced.delete(linkId);
  update({ replaced });
}

/** After Disconnect all no address held here works, and none may be offered. */
export function discardTelegramConnects() {
  connectEpoch += 1;
  update({ connects: new Map(), replaced: new Set() });
}

/** A module's state outlives a rendered tree, and with it the account that drew it. */
export function resetTelegramPageState() {
  update(EMPTY);
}
