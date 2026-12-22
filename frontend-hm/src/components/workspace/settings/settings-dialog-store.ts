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
/**
 * The entry of each window that is open now, and the window's name. A name
 * comes up again, so each opening has an entry no other one can stand for.
 */
const windows = new Map<string, string>();
let openings = 0;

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

/** What an entry holds open: nothing once its window has closed. */
const layerOf = (entry: string) =>
  entry.startsWith(HISTORY_PAGE) ? entry : windows.get(entry);

const openLayers = () =>
  historyLayers().flatMap((entry) => layerOf(entry) ?? []);

// A window whose entry history went below has closed. Forward does not bring
// it back. Added before any window listens.
if (typeof window !== "undefined")
  window.addEventListener("popstate", () => {
    const layers = historyLayers();
    for (const entry of windows.keys())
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
          // Of one app the company has a set-up and what follows it. Every
          // other address of the kind leads to the list of all of them.
          ?.replace(
            /^company\/(?!telegram$|[^/]+\/(?:setup|ready)$).*$/,
            "company",
          ) ??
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
/** Another page in the place of this one, so that Back does not return here. */
export function replaceChatApp(app: string) {
  write("replaceState", "channels", settingsHistory(), app);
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

/** A move out of Settings that has not arrived yet. */
let closing = false;

export function setSettingsDialogOpen(open: boolean) {
  // A second move would go past the page that Settings was opened on.
  if (open || !snapshot.open || closing) return;
  const marker = settingsHistory();
  if (marker && marker.depth > 0) {
    closing = true;
    // A page that the browser keeps and shows again does not wait.
    const wait = new AbortController();
    for (const type of ["popstate", "pagehide"])
      window.addEventListener(
        type,
        () => {
          wait.abort();
          closing = false;
        },
        { signal: wait.signal },
      );
    stripLinkOnReturn = marker.fromLink;
    window.history.go(-marker.depth);
  } else {
    write("replaceState", undefined);
  }
}

let leaving = false;

/**
 * Close Settings for another page of the product. Closing gives back the
 * window's history entries later than a navigation begins, which would undo
 * it: go on only once they are given back.
 */
export function leaveSettingsThen(navigate: () => void) {
  if (leaving || !snapshot.open) return;
  if (!settingsHistory()?.depth) {
    setSettingsDialogOpen(false);
    navigate();
    return;
  }
  leaving = true;
  // The wait ends with the page too. One that the browser keeps and shows
  // again must not hold it, nor move on a later Back.
  const wait = new AbortController();
  const settle = () => {
    wait.abort();
    leaving = false;
  };
  window.addEventListener(
    "popstate",
    () => {
      settle();
      navigate();
    },
    { signal: wait.signal },
  );
  window.addEventListener("pagehide", settle, { signal: wait.signal });
  setSettingsDialogOpen(false);
}

export function pushSettingsLayer(layer: string) {
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  // A closed window keeps its place, so positions still count the entries.
  const below = historyLayers().map((entry) => (layerOf(entry) ? entry : ""));
  let entry = layer;
  if (!layer.startsWith(HISTORY_PAGE)) {
    // The time of the load keeps an earlier load's entries apart.
    entry = `${performance.timeOrigin}:${++openings}:${layer}`;
    windows.set(entry, layer);
  }
  write("pushState", snapshot.section, {
    ...marker,
    depth: marker.depth + 1,
    layers: [...below, entry],
  });
}

/** Go back to an open layer, closing those above it. False if it is not open. */
export function returnToSettingsLayer(layer: string) {
  const layers = historyLayers();
  const at = layers.map(layerOf).lastIndexOf(layer);
  if (at < 0) return false;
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
  const open = layers.flatMap((entry, at) => (layerOf(entry) ? [at] : []));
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
