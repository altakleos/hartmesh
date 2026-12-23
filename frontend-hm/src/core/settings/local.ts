import type { AgentThreadContext } from "../threads";

export type TokenUsageInlineMode = "off" | "per_turn";

export const DEFAULT_LOCAL_SETTINGS: LocalSettings = {
  notification: {
    enabled: true,
  },
  telegram: {
    offerDismissed: false,
  },
  tokenUsage: {
    inlineMode: "per_turn",
  },
  context: {
    model_name: undefined,
    mode: undefined,
    reasoning_effort: undefined,
  },
};

export const LOCAL_SETTINGS_KEY = "deerflow.local-settings";
/**
 * A person's model pick lives in its own keys. Older bundles kept a model
 * name in `context.model_name` of LOCAL_SETTINGS_KEY and under
 * LEGACY_THREAD_MODEL_KEY_PREFIX, and wrote the shown row there; this code
 * reads those once (see adoptLegacyPicks) and never writes them.
 */
export const MODEL_PICK_KEY = "deerflow.model-pick";
export const THREAD_MODEL_KEY_PREFIX = "deerflow.model-pick.thread.";
export const LEGACY_THREAD_MODEL_KEY_PREFIX = "deerflow.thread-model.";

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

/**
 * Best-effort localStorage facade.
 *
 * Safari private mode, Firefox strict containers, some embedded WebViews, and
 * quotas already filled by sibling tabs throw ``SecurityError`` or
 * ``QuotaExceededError`` from ``getItem``/``setItem``. Without a guard those
 * exceptions bubble into React render handlers and break the composer /
 * settings panel. This wrapper traps every storage exception so callers can
 * always fall back to a sane default.
 */
export const safeLocalStorage = {
  getItem(key: string): string | null {
    if (!isBrowser()) return null;
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  setItem(key: string, value: string): boolean {
    if (!isBrowser()) return false;
    try {
      window.localStorage.setItem(key, value);
      return true;
    } catch {
      return false;
    }
  },
  removeItem(key: string): boolean {
    if (!isBrowser()) return false;
    try {
      window.localStorage.removeItem(key);
      return true;
    } catch {
      return false;
    }
  },
};

export interface LocalSettings {
  notification: {
    enabled: boolean;
  };
  telegram: {
    offerDismissed: boolean;
  };
  tokenUsage: {
    inlineMode: TokenUsageInlineMode;
  };
  context: Omit<
    AgentThreadContext,
    | "thread_id"
    | "is_plan_mode"
    | "thinking_enabled"
    | "subagent_enabled"
    | "model_name"
    | "reasoning_effort"
  > & {
    model_name?: string | undefined;
    mode: "flash" | "thinking" | "pro" | "ultra" | undefined;
    reasoning_effort?: "minimal" | "low" | "medium" | "high";
  };
}

function mergeLocalSettings(settings?: Partial<LocalSettings>): LocalSettings {
  return {
    ...DEFAULT_LOCAL_SETTINGS,
    context: {
      ...DEFAULT_LOCAL_SETTINGS.context,
      ...settings?.context,
    },
    tokenUsage: {
      // Older bundles could also store "step_debug", which no screen shows now.
      inlineMode:
        settings?.tokenUsage?.inlineMode === "off" ? "off" : "per_turn",
    },
    notification: {
      ...DEFAULT_LOCAL_SETTINGS.notification,
      ...settings?.notification,
    },
    telegram: {
      ...DEFAULT_LOCAL_SETTINGS.telegram,
      ...settings?.telegram,
    },
  };
}

function getThreadModelStorageKey(threadId: string): string {
  return `${THREAD_MODEL_KEY_PREFIX}${threadId}`;
}

export function getThreadModelName(threadId: string): string | undefined {
  if (!isBrowser()) {
    return undefined;
  }
  return (
    safeLocalStorage.getItem(getThreadModelStorageKey(threadId)) ?? undefined
  );
}

export function saveThreadModelName(
  threadId: string,
  modelName: string | undefined,
) {
  if (!isBrowser()) {
    return;
  }
  const key = getThreadModelStorageKey(threadId);
  if (!modelName) {
    safeLocalStorage.removeItem(key);
    return;
  }
  safeLocalStorage.setItem(key, modelName);
}

export function applyThreadModelOverride(
  settings: LocalSettings,
  threadModelName: string | undefined,
): LocalSettings {
  if (!threadModelName) {
    return settings;
  }
  return {
    ...settings,
    context: {
      ...settings.context,
      model_name: threadModelName,
    },
  };
}

function readStoredSettings(): Partial<LocalSettings> | undefined {
  const json = safeLocalStorage.getItem(LOCAL_SETTINGS_KEY);
  try {
    if (json) return JSON.parse(json) as Partial<LocalSettings>;
  } catch {}
  return undefined;
}

/** The model name an older bundle left in the settings JSON, if any. */
export function getLegacyModelName(): string | undefined {
  const name = readStoredSettings()?.context?.model_name;
  return typeof name === "string" && name ? name : undefined;
}

export function getLocalSettings(): LocalSettings {
  if (!isBrowser()) {
    return DEFAULT_LOCAL_SETTINGS;
  }
  const settings = mergeLocalSettings(readStoredSettings());
  return {
    ...settings,
    context: {
      ...settings.context,
      model_name: safeLocalStorage.getItem(MODEL_PICK_KEY) ?? undefined,
    },
  };
}

export function saveLocalSettings(
  settings: LocalSettings,
  { savePick = false }: { savePick?: boolean } = {},
) {
  if (!isBrowser()) {
    return;
  }
  const { model_name, ...context } = settings.context;
  // The settings JSON keeps whatever model name an older bundle wrote there.
  const legacy = getLegacyModelName();
  safeLocalStorage.setItem(
    LOCAL_SETTINGS_KEY,
    JSON.stringify({
      ...settings,
      context: { ...context, ...(legacy ? { model_name: legacy } : {}) },
    }),
  );
  // The cached model may predate a change in another tab. Only an explicit
  // pick, clear or migration can update this key.
  if (!savePick) return;
  if (model_name) safeLocalStorage.setItem(MODEL_PICK_KEY, model_name);
  else safeLocalStorage.removeItem(MODEL_PICK_KEY);
}
