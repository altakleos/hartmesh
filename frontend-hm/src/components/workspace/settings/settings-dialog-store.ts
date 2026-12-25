"use client";

import { useSyncExternalStore } from "react";

import { isSettingsSection, type SettingsSectionId } from "./settings-sections";

export type SettingsLocation = SettingsSectionId | "list";

const CONNECTIONS_PAGES = ["services", "company", "address"] as const;
export type ConnectionsPage = (typeof CONNECTIONS_PAGES)[number];
const PEOPLE_PAGES = ["add", "message"] as const;
/**
 * Shows a link that nobody can see again. No address leads to it: only its
 * entry in the history says so, without the link.
 */
export const LINK_PAGE = "link";
/** What each section calls the page inside it in the address. */
const PAGE_NAMES: Partial<Record<SettingsLocation, string>> = {
  channels: "chat_app",
  connections: "connections_page",
  people: "people_page",
};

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
  /** The windows that were under this page when it was opened. */
  appLayers?: number;
  layers?: string[];
  /** It is the entry of `LINK_PAGE`. */
  link?: boolean;
  /** Opened from a page, to which its "Back" returns. */
  direct?: boolean;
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
  app = location === snapshot.section ? snapshot.app : undefined,
  url = new URL(window.location.href),
) {
  if (snapshot.app === "telegram" && app !== "telegram") {
    url.searchParams.delete("telegram");
    url.searchParams.delete("telegram_setup");
  }
  // Each section with pages inside it names the open one in the address.
  const page = location && PAGE_NAMES[location];
  for (const name of Object.values(PAGE_NAMES))
    if (app && app !== LINK_PAGE && name === page)
      url.searchParams.set(name, app);
    else url.searchParams.delete(name);
  if (location) {
    url.searchParams.set("settings", location);
  } else {
    url.searchParams.delete("settings");
    url.searchParams.delete("telegram");
    url.searchParams.delete("telegram_setup");
  }
  // Let the App Router wrap native history and update its search-param hooks.
  // Its private history state is copied by the App Router itself.
  window.history[method](
    marker ? { [KEY]: { ...marker, link: app === LINK_PAGE } } : null,
    "",
    url,
  );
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
  // Old addresses of renamed and removed sections keep working.
  const section =
    raw === "tools" || raw === "integrations"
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
          // Of one app the company has a set-up and what follows it, and of
          // Slack a second way to set it up. Every other address of the kind
          // leads to the list of all of them.
          ?.replace(
            /^company\/(?!telegram$|slack\/own$|[^/]+\/(?:setup|ready)$).*$/,
            "company",
          ) ??
        (search.has("telegram") || search.has("telegram_setup")
          ? "telegram"
          : undefined))
      : raw === "connections"
        ? CONNECTIONS_PAGES.find((id) => id === search.get("connections_page"))
        : raw === "people"
          ? (PEOPLE_PAGES.find((id) => id === search.get("people_page")) ??
            (settingsHistory()?.link ? LINK_PAGE : undefined))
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

/**
 * A move through history is on its way. A second one would go past where the
 * first leads, so presses wait until it has landed.
 */
let moving = false;

function travel(entries: number, landed?: () => void) {
  moving = true;
  // A page that the browser keeps and shows again does not wait, nor move on
  // a later Back.
  const wait = new AbortController();
  const end = (event: Event) => {
    wait.abort();
    moving = false;
    if (event.type === "popstate") landed?.();
  };
  for (const type of ["popstate", "pagehide"])
    window.addEventListener(type, end, { signal: wait.signal });
  window.history.go(-entries);
}

/** The entries from the one before the open page to here, windows included. */
function entriesOfPage(marker: SettingsHistory, pages = 1) {
  return pages + historyLayers().length - (marker.appLayers ?? 0);
}

export function selectSettingsSection(section: SettingsSectionId) {
  if (moving) return;
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  if (
    (snapshot.section === "connections" || snapshot.section === "people") &&
    snapshot.app &&
    marker.appDepth
  ) {
    // Below the page first: replaced where it stands, it would leave two
    // entries that show the same, and one Back that does nothing.
    travel(entriesOfPage(marker, marker.appDepth), () =>
      selectSettingsSection(section),
    );
    return;
  }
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

export function openChatApp(
  app: string,
  section: "channels" | "connections" | "people" = "channels",
) {
  if (!snapshot.open) openSettingsDialog(section);
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  write(
    "pushState",
    section,
    {
      ...marker,
      depth: marker.depth + 1,
      appDepth: (marker.appDepth ?? 0) + 1,
      appLayers: marker.layers?.length ?? 0,
    },
    app,
  );
}
/** A section, or a page inside it, over a page to which "Back" returns. */
export function openPageOver(
  section: SettingsSectionId,
  app: string | undefined,
  opener: HTMLElement,
) {
  if (snapshot.open || moving) return;
  snapshot = { ...snapshot, opener };
  write(
    "pushState",
    section,
    {
      depth: 1,
      fromLink: false,
      direct: true,
      appDepth: app ? 1 : 0,
      appLayers: 0,
    },
    app,
  );
}
/** Another section above the open one, to which "Back" returns. */
export function openSectionOver(section: SettingsSectionId) {
  if (moving) return;
  const marker = settingsHistory() ?? { depth: 0, fromLink: true };
  write(
    "pushState",
    section,
    { ...marker, depth: marker.depth + 1, appDepth: 0 },
    "",
  );
}
/** Another page in the place of this one, so that Back does not return here. */
export function replaceChatApp(app: string) {
  write("replaceState", "channels", settingsHistory(), app);
}
/** In the place of an open page of People, or else above the list. */
export function openLinkPage() {
  if (!snapshot.app) return openChatApp(LINK_PAGE, "people");
  write(
    "replaceState",
    "people",
    settingsHistory() ?? { depth: 0, fromLink: true },
    LINK_PAGE,
  );
}
/** One step back from the page of an app, or of a list of connections. */
export function backFromChatApp() {
  if (moving) return;
  const marker = settingsHistory();
  // A reload leaves the entry of a window that it has closed above the page.
  if (marker?.appDepth) travel(entriesOfPage(marker));
  else
    write(
      "replaceState",
      snapshot.section,
      marker,
      snapshot.app?.split("/").slice(0, -1).join("/") ?? "",
    );
}
export function backToSettingsList() {
  if (moving) return;
  const marker = settingsHistory();
  if (
    marker &&
    !marker.layers?.length &&
    (marker.direct || marker.depth > (marker.fromLink ? 0 : 1))
  ) {
    travel(1);
  } else {
    write("replaceState", "list", marker);
  }
}

export function setSettingsDialogOpen(open: boolean) {
  if (!open) closeSettings();
}

function closeSettings(landed?: () => void) {
  if (moving || !snapshot.open) return;
  const marker = settingsHistory();
  if (marker && marker.depth > 0) {
    stripLinkOnReturn = marker.fromLink;
    travel(marker.depth, landed);
  } else {
    write("replaceState", undefined);
    landed?.();
  }
}

/**
 * Close Settings for another page of the product. Closing gives back the
 * window's history entries later than a navigation begins, which would undo
 * it: go on only once they are given back.
 */
export function leaveSettingsThen(navigate: () => void) {
  closeSettings(navigate);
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
 * Somebody comes back from another site to an address of Connections, or of one
 * of the company's chat apps. Put the product's page under Settings again, as
 * if Settings had been opened there, and the section under a page of it. All at
 * once: the router would write the address later, without these entries.
 */
export function rebuildSettingsHistory(address: string) {
  const target = () => new URL(address, window.location.href);
  if (window.location.href === target().href) return;
  const marker = settingsHistory();
  const search = target().searchParams;
  const section =
    search.get("settings") === "channels" ? "channels" : "connections";
  if (marker) {
    write("replaceState", section, marker, undefined, target());
    return;
  }
  const phone = window.matchMedia(PHONE).matches;
  const at = (depth: number) => ({ depth, fromLink: false });
  const page =
    search.get(section === "channels" ? "chat_app" : "connections_page") ?? "";
  // The page of one app stands under the list of them.
  const pages = page.startsWith("company/") ? ["company", page] : [page];
  write("replaceState", undefined, undefined, "", target());
  if (phone) write("pushState", "list", at(1), "", target());
  const root = phone ? 2 : 1;
  write("pushState", section, at(root), "", target());
  if (page)
    pages.forEach((name, place) =>
      write(
        "pushState",
        section,
        { ...at(root + place + 1), appDepth: place + 1 },
        name,
        target(),
      ),
    );
}

/** Return from nested sheets to the current section before leaving the page. */
export function closeSettingsLayers(after?: () => void) {
  if (moving) {
    // Asked while history is on its way: done once it has landed.
    window.addEventListener("popstate", () => closeSettingsLayers(after), {
      once: true,
    });
    return;
  }
  const layers = historyLayers();
  // The entry of the first open layer, and all above it, go.
  const first = layers.findIndex((entry) => layerOf(entry));
  if (first < 0) {
    after?.();
    return;
  }
  closingLayers = true;
  travel(layers.length - first, () => {
    closingLayers = false;
    after?.();
  });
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
