"use client";

import { useSyncExternalStore } from "react";

import { isSettingsSection, type SettingsSectionId } from "./settings-sections";

export type SettingsLocation = SettingsSectionId | "list";

type SettingsDialogState = {
  open: boolean;
  section: SettingsLocation;
  app?: string;
  opener: HTMLElement | null;
};

type SettingsHistory = {
  depth: number;
  fromLink: boolean;
  appDepth?: number;
  layers?: string[];
};

/** Pages with this prefix are drawn from history, so their entries stay open. */
export const HISTORY_PAGE = "ai-models-";
// A window's name can come up again after a load. This tells the two apart.
const LOAD = `${performance.timeOrigin}:`;
/** The windows that are open now: the browser keeps entries of closed ones. */
const windows = new Set<string>();

const KEY = "workspaceSettings";
const PHONE = "(width < 768px)";
const CLOSED: SettingsDialogState = {
  open: false,
  section: "list",
  opener: null,
};
let snapshot = CLOSED;
let stripLinkOnReturn = false;
let closingLayers = false;
let keptLayers = 0;
let returningLayer: string | undefined;
const listeners = new Set<() => void>();

function settingsHistory(): SettingsHistory | undefined {
  return window.history.state?.[KEY] as SettingsHistory | undefined;
}

/** The layers in history, one for each entry that was pushed. */
function historyLayers(): string[] {
  return settingsHistory()?.layers ?? [];
}

const stored = (layer: string) =>
  layer.startsWith(HISTORY_PAGE) ? layer : LOAD + layer;

const isOpen = (entry: string) =>
  entry.startsWith(HISTORY_PAGE) || windows.has(entry);

const openLayers = () =>
  historyLayers()
    .filter(isOpen)
    .map((entry) => entry.replace(LOAD, ""));

// A window whose entry history went below has closed. Forward does not bring
// it back. Added before any window listens.
if (typeof window !== "undefined")
  window.addEventListener("popstate", () => {
    const layers = historyLayers();
    for (const entry of windows)
      if (!layers.includes(entry)) windows.delete(entry);
  });

function write(
  method: "pushState" | "replaceState",
  location: SettingsLocation | undefined,
  marker?: SettingsHistory,
  app = location === "channels" ? snapshot.app : undefined,
  url = new URL(window.location.href),
) {
  if (snapshot.app === "telegram" && app !== "telegram") {
    url.searchParams.delete("telegram");
    url.searchParams.delete("telegram_setup");
  }
  if (app) url.searchParams.set("chat_app", app);
  else url.searchParams.delete("chat_app");
  if (location) {
    url.searchParams.set("settings", location);
  } else {
    url.searchParams.delete("settings");
    url.searchParams.delete("telegram");
    url.searchParams.delete("telegram_setup");
  }
  // Let the App Router wrap native history and update its search-param hooks.
  // Its private history state is copied by the App Router itself.
  window.history[method](marker ? { [KEY]: marker } : null, "", url);
  syncSettingsLocation();
}

export function subscribeSettingsDialog(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getSettingsDialogSnapshot() {
  return snapshot;
}

export function onSettingsPopState() {
  if (stripLinkOnReturn) {
    stripLinkOnReturn = false;
    write("replaceState", undefined);
    return;
  }
  syncSettingsLocation();
}

export function syncSettingsLocation() {
  const raw = new URL(window.location.href).searchParams.get("settings");
  // Old addresses of renamed sections keep working.
  const section =
    raw === "tools"
      ? "connections"
      : raw === "providerKeys"
        ? "aiModels"
        : raw === "list" || isSettingsSection(raw)
          ? raw
          : raw
            ? "account"
            : "list";
  const open = raw !== null;
  const search = new URL(location.href).searchParams;
  const app =
    section === "channels"
      ? (search
          .get("chat_app")
          // The company's page of one app gave way to the list of all of them.
          ?.replace(/^company\/(?!telegram$).*$/, "company") ??
        (search.has("telegram") || search.has("telegram_setup")
          ? "telegram"
          : undefined))
      : undefined;
  if (
    snapshot.open === open &&
    snapshot.section === section &&
    snapshot.app === app
  )
    return;
  snapshot = {
    open,
    section,
    ...(app ? { app } : {}),
    opener: open ? snapshot.opener : null,
  };
  for (const listener of listeners) listener();
}

export function openSettingsDialog(
  section: SettingsSectionId | undefined = undefined,
  trigger?: HTMLElement | null,
  options?: { replaceHistoryEntry?: boolean },
) {
  const phone = window.matchMedia(PHONE).matches;
  const initial = phone ? "list" : (section ?? "account");
  if (!snapshot.open) {
    snapshot = {
      ...snapshot,
      opener:
        trigger ??
        (document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null),
    };
    write(
      options?.replaceHistoryEntry ? "replaceState" : "pushState",
      initial,
      {
        depth: 1,
        fromLink: false,
      },
    );
    if (phone && section) selectSettingsSection(section);
    return;
  }
  if (section) selectSettingsSection(section);
}

export function selectSettingsSection(section: SettingsSectionId) {
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  if (snapshot.app) {
    write("replaceState", section, { ...marker, appDepth: 0 }, "");
    return;
  }
  if (window.matchMedia(PHONE).matches && snapshot.section === "list") {
    write("pushState", section, { ...marker, depth: marker.depth + 1 });
  } else {
    write("replaceState", section, marker);
  }
}

export function openChatApp(app: string) {
  if (!snapshot.open) openSettingsDialog("channels");
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  write(
    "pushState",
    "channels",
    {
      ...marker,
      depth: marker.depth + 1,
      appDepth: (marker.appDepth ?? 0) + 1,
    },
    app,
  );
}
export function backFromChatApp() {
  const marker = settingsHistory();
  if (marker?.appDepth) window.history.back();
  else
    write(
      "replaceState",
      "channels",
      marker,
      snapshot.app?.split("/").slice(0, -1).join("/") ?? "",
    );
}
export function backToSettingsList() {
  const marker = settingsHistory();
  if (
    marker &&
    !marker.layers?.length &&
    marker.depth > (marker.fromLink ? 0 : 1)
  ) {
    window.history.back();
  } else {
    write("replaceState", "list", marker);
  }
}

export function setSettingsDialogOpen(open: boolean) {
  if (open || !snapshot.open) return;
  const marker = settingsHistory();
  if (marker && marker.depth > 0) {
    stripLinkOnReturn = marker.fromLink;
    window.history.go(-marker.depth);
  } else {
    write("replaceState", undefined);
  }
}

export function pushSettingsLayer(layer: string) {
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  // A closed window keeps its place, so positions still count the entries.
  const below = historyLayers().map((entry) => (isOpen(entry) ? entry : ""));
  if (!layer.startsWith(HISTORY_PAGE)) windows.add(stored(layer));
  write("pushState", snapshot.section, {
    ...marker,
    depth: marker.depth + 1,
    layers: [...below, stored(layer)],
  });
}

/** Go back to an open layer, closing those above it. False if it is not open. */
export function returnToSettingsLayer(layer: string) {
  const layers = historyLayers();
  const at = layers.lastIndexOf(stored(layer));
  if (at < 0 || !isOpen(stored(layer))) return false;
  if (at < layers.length - 1 && !returningLayer) {
    // Name the destination at once. Otherwise a confirmation that unmounts
    // meanwhile also goes Back for its own entry.
    returningLayer = layer;
    window.addEventListener(
      "popstate",
      () => {
        returningLayer = undefined;
      },
      { once: true },
    );
    window.history.go(at + 1 - layers.length);
  }
  return true;
}

/**
 * Somebody comes back from another site to an address of Connections. Put the
 * product's page under Settings again, as if Settings had been opened there.
 * All at once: the router would write the address later, without these entries.
 */
export function rebuildConnectionsHistory(address: string) {
  const target = () => new URL(address, window.location.href);
  if (window.location.href === target().href) return;
  const marker = settingsHistory();
  if (marker) {
    write("replaceState", "connections", marker, undefined, target());
    return;
  }
  const phone = window.matchMedia(PHONE).matches;
  const at = (depth: number) => ({ depth, fromLink: false });
  write("replaceState", undefined, undefined, undefined, target());
  if (phone) write("pushState", "list", at(1), undefined, target());
  write("pushState", "connections", at(phone ? 2 : 1), undefined, target());
}

/**
 * Return from nested sheets to the current section before leaving the page, or
 * to the first `keep` of them.
 */
export function closeSettingsLayers(after?: () => void, keep = 0) {
  if (closingLayers) {
    // This call closes what the first one keeps.
    if (keptLayers > keep)
      window.addEventListener(
        "popstate",
        () => closeSettingsLayers(after, keep),
        { once: true },
      );
    return;
  }
  const layers = historyLayers();
  const open = layers.flatMap((entry, at) => (isOpen(entry) ? [at] : []));
  // The entry of the first layer to close, and all above it.
  const first = open[keep];
  if (first === undefined) {
    after?.();
    return;
  }
  closingLayers = true;
  keptLayers = keep;
  window.addEventListener(
    "popstate",
    () => {
      closingLayers = false;
      after?.();
    },
    { once: true },
  );
  window.history.go(first - layers.length);
}

export function isSettingsLayerActive(layer: string) {
  return openLayers().includes(layer);
}

export function activeSettingsLayer() {
  return closingLayers ? undefined : (returningLayer ?? openLayers().at(-1));
}

export function useSettingsDialog() {
  const current = useSyncExternalStore(
    subscribeSettingsDialog,
    getSettingsDialogSnapshot,
    () => CLOSED,
  );
  return {
    ...current,
    openSettings: openSettingsDialog,
    setSettingsOpen: setSettingsDialogOpen,
  };
}
