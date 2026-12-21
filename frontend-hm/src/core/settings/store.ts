import type { Model } from "@/core/models/types";
import type { ReasoningEffort } from "@/core/threads/run-context";

import {
  DEFAULT_LOCAL_SETTINGS,
  LEGACY_THREAD_MODEL_KEY_PREFIX,
  LOCAL_SETTINGS_KEY,
  MODEL_PICK_KEY,
  THREAD_MODEL_KEY_PREFIX,
  getLegacyModelName,
  getLocalSettings,
  getThreadModelName,
  safeLocalStorage,
  saveLocalSettings,
  saveThreadModelName,
  type LocalSettings,
} from "./local";

type Listener = () => void;

export type LocalSettingsSetter = <K extends keyof LocalSettings>(
  key: K,
  value: Partial<LocalSettings[K]>,
) => void;

const listeners = new Set<Listener>();
const threadModelNames = new Map<string, string | undefined>();
const THREAD_EFFORT_KEY_PREFIX = "deerflow.thread-reasoning-effort.";
const threadEfforts = new Map<string, string | undefined>();

let baseSettings: LocalSettings = DEFAULT_LOCAL_SETTINGS;
let baseSettingsLoaded = false;
let storageListenerRegistered = false;

function emitChange() {
  for (const listener of listeners) {
    listener();
  }
}

function ensureBaseSettingsLoaded() {
  if (baseSettingsLoaded || typeof window === "undefined") {
    return;
  }

  baseSettings = getLocalSettings();
  baseSettingsLoaded = true;
}

function ensureStorageListenerRegistered() {
  if (storageListenerRegistered || typeof window === "undefined") {
    return;
  }

  window.addEventListener("storage", handleStorage);
  storageListenerRegistered = true;
}

function mergeSettingsSection<K extends keyof LocalSettings>(
  settings: LocalSettings,
  key: K,
  value: Partial<LocalSettings[K]>,
): LocalSettings {
  return {
    ...settings,
    [key]: {
      ...settings[key],
      ...value,
    },
  } as LocalSettings;
}

function handleStorage(event: StorageEvent) {
  if (event.storageArea && event.storageArea !== localStorage) {
    return;
  }

  ensureBaseSettingsLoaded();

  if (event.key === null) {
    baseSettings = getLocalSettings();
    threadModelNames.clear();
    threadEfforts.clear();
    emitChange();
    return;
  }

  if (event.key === LOCAL_SETTINGS_KEY || event.key === MODEL_PICK_KEY) {
    baseSettings = getLocalSettings();
    emitChange();
    return;
  }

  if (event.key.startsWith(THREAD_EFFORT_KEY_PREFIX)) {
    threadEfforts.delete(event.key.slice(THREAD_EFFORT_KEY_PREFIX.length));
    emitChange();
    return;
  }
  if (!event.key.startsWith(THREAD_MODEL_KEY_PREFIX)) {
    return;
  }

  const threadId = event.key.slice(THREAD_MODEL_KEY_PREFIX.length);
  threadModelNames.set(threadId, getThreadModelName(threadId));
  emitChange();
}

export function subscribe(listener: Listener): () => void {
  ensureBaseSettingsLoaded();
  ensureStorageListenerRegistered();
  listeners.add(listener);

  return () => {
    listeners.delete(listener);
  };
}

export function getBaseSettingsSnapshot(): LocalSettings {
  ensureBaseSettingsLoaded();
  return baseSettings;
}

export function getThreadModelSnapshot(threadId: string): string | undefined {
  ensureBaseSettingsLoaded();

  if (!threadModelNames.has(threadId)) {
    threadModelNames.set(threadId, getThreadModelName(threadId));
  }

  return threadModelNames.get(threadId);
}

export function getThreadEffortOverride(
  threadId?: string | null,
): ReasoningEffort | undefined {
  if (!threadId) return undefined;
  const effort = threadEfforts.has(threadId)
    ? threadEfforts.get(threadId)
    : safeLocalStorage.getItem(THREAD_EFFORT_KEY_PREFIX + threadId);
  return effort === "minimal" ||
    effort === "low" ||
    effort === "medium" ||
    effort === "high"
    ? effort
    : undefined;
}

export function rememberThreadEffortChoice(
  threadId: string,
  effort: string | undefined,
) {
  const key = THREAD_EFFORT_KEY_PREFIX + threadId;
  const saved =
    effort === undefined
      ? safeLocalStorage.removeItem(key)
      : safeLocalStorage.setItem(key, effort);
  if (saved) threadEfforts.delete(threadId);
  else threadEfforts.set(threadId, effort);
  emitChange();
}

/** Another chat may have resolved the shared model before this one sees the catalog. */
export function reconcileThreadEffort(
  threadId: string,
  previousModel: unknown,
  model: Model,
) {
  if (typeof previousModel !== "string") return;
  const effort = getThreadEffortOverride(threadId);
  if (!effort) return;
  if (previousModel !== model.name || !model.supports_reasoning_effort)
    rememberThreadEffortChoice(threadId, undefined);
}

export const updateLocalSettings: LocalSettingsSetter = (key, value) => {
  ensureBaseSettingsLoaded();
  ensureStorageListenerRegistered();

  baseSettings = mergeSettingsSection(baseSettings, key, value);
  saveLocalSettings(baseSettings);
  emitChange();
};

function legacyThreadModelKeys(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const keys: string[] = [];
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index);
      if (key?.startsWith(LEGACY_THREAD_MODEL_KEY_PREFIX)) keys.push(key);
    }
    return keys;
  } catch {
    return [];
  }
}

/**
 * Copy the names older bundles stored into the pick keys, except `skip` and
 * except where a pick already exists. The older keys are left as they are.
 */
export function adoptLegacyPicks(skip: string | undefined) {
  ensureBaseSettingsLoaded();
  ensureStorageListenerRegistered();
  const global = getLegacyModelName();
  if (global && global !== skip && !baseSettings.context.model_name) {
    baseSettings = mergeSettingsSection(baseSettings, "context", {
      model_name: global,
    });
    saveLocalSettings(baseSettings);
  }
  for (const key of legacyThreadModelKeys()) {
    const name = safeLocalStorage.getItem(key);
    const threadId = key.slice(LEGACY_THREAD_MODEL_KEY_PREFIX.length);
    if (!name || name === skip || getThreadModelName(threadId)) continue;
    saveThreadModelName(threadId, name);
    threadModelNames.set(threadId, name);
  }
  emitChange();
}

export function updateThreadSettings<K extends keyof LocalSettings>(
  threadId: string,
  key: K,
  value: Partial<LocalSettings[K]>,
) {
  ensureBaseSettingsLoaded();
  ensureStorageListenerRegistered();

  const nextBaseSettings = mergeSettingsSection(baseSettings, key, value);
  baseSettings = nextBaseSettings;
  saveLocalSettings(baseSettings);

  if (
    key === "context" &&
    Object.prototype.hasOwnProperty.call(value, "model_name")
  ) {
    const contextValue = value as Partial<LocalSettings["context"]>;
    const threadModelName = contextValue.model_name;
    threadModelNames.set(threadId, threadModelName);
    saveThreadModelName(threadId, threadModelName);
  }

  emitChange();
}
