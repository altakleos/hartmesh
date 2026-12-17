"use client";
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";

import { browserFolder, parentFolder } from "./browser";
import { useFileActionLifetime } from "./file-action-lifetime";
import type { FileListOrder } from "./selection";

interface ViewState {
  query: string;
  order: FileListOrder;
  count: number;
  scroll: number;
  control?: string;
}
const initial: ViewState = { query: "", order: "name", count: 100, scroll: 0 };
const sessions = new WeakMap<
  AbortSignal,
  Map<
    string,
    { source: string; grant: string; scope: string; value: ViewState }
  >
>();
/** When a mounted route observes a definite loss, retire that source's saved names and queries. */
export function useRetireBrowserHistory(source: string, denied: boolean) {
  const { signal } = useFileActionLifetime();
  useLayoutEffect(() => {
    const entries = sessions.get(signal);
    if (!denied || !entries) return;
    for (const [key, record] of entries)
      if (record.source === source) entries.delete(key);
  }, [source, denied, signal]);
}

/** History contains only an opaque ID. File names and search text live in the current session. */
export function useBrowserHistory(
  source: string,
  grant: string,
  folder: string,
  ready = true,
  searchMode?: boolean,
  defaultOrder: FileListOrder = "name",
) {
  const { signal } = useFileActionLifetime();
  const defaultView = useMemo(
    () => ({ ...initial, order: defaultOrder }),
    [defaultOrder],
  );
  const scope = JSON.stringify([source, grant, folder]);
  const entry = useRef<string>("");
  const container = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [view, setView] = useState<ViewState>(defaultView);
  const value = useRef<ViewState>(defaultView);
  const restore = useRef(false);
  const restoreFocus = useRef(false);
  const readEntry = useCallback(() => {
    let map = sessions.get(signal);
    if (!map) {
      map = new Map();
      sessions.set(signal, map);
    }
    for (const [id, record] of map)
      if (record.source === source && record.grant !== grant) map.delete(id);
    const key: unknown = history.state?.fileBrowserEntry;
    const previous = typeof key === "string" ? map.get(key) : undefined;
    // Preserve the workspace tab order on a direct visit. Later folder and
    // history navigation can restore focus within an existing browser session.
    if (key !== entry.current) restoreFocus.current = map.size > 0;
    entry.current =
      typeof key === "string" && previous?.scope === scope
        ? key
        : crypto.randomUUID();
    const next = previous?.scope === scope ? previous.value : defaultView;
    map.set(entry.current, { source, grant, scope, value: next });
    if (map.size > 200) map.delete(map.keys().next().value!);
    history.replaceState(
      { ...history.state, fileBrowserEntry: entry.current },
      "",
    );
    value.current = next;
    setView(next);
    restore.current = true;
  }, [source, grant, scope, signal, defaultView]);
  useLayoutEffect(() => {
    const href = window.location.href;
    readEntry();
    const onPopState = () => {
      const key: unknown = history.state?.fileBrowserEntry;
      if (key === entry.current) return;
      const matchingEntry =
        typeof key === "string" &&
        sessions.get(signal)?.get(key)?.scope === scope;
      // After a reload the previous list entry has an opaque key that
      // this session has never seen. Adopt the page, never an old grant.
      const params = new URLSearchParams(window.location.search);
      const tab = params.get("tab") ?? "personal";
      const sameList =
        window.location.pathname === "/workspace/files" &&
        (source === "personal" || source === "shared") &&
        source === tab &&
        browserFolder(
          params.get("folder") ?? parentFolder(params.get("file") ?? ""),
        ) === folder;
      if (matchingEntry || window.location.href === href || sameList) {
        readEntry();
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [readEntry, scope, signal, source, folder]);
  function openCurrentFolder() {
    // Search and its containing folder can share a URL but have distinct Back entries.
    history.pushState({ ...history.state, fileBrowserEntry: undefined }, "");
    readEntry();
  }
  const save = useCallback(
    (change: Partial<ViewState>, render = true) => {
      const record = sessions.get(signal)?.get(entry.current);
      if (signal.aborted || record?.scope !== scope) return;
      const next = { ...value.current, ...change };
      value.current = next;
      record.value = next;
      if (render) setView(next);
    },
    [signal, scope],
  );
  useLayoutEffect(() => {
    if (
      !ready ||
      (searchMode !== undefined && searchMode !== Boolean(view.query.trim())) ||
      !restore.current ||
      !container.current ||
      view !== value.current
    )
      return;
    restore.current = false;
    const returnToConversations =
      source === "shared" &&
      history.state?.sharedConversationsReturnFocus === true;
    const shortcut = returnToConversations
      ? container.current.querySelector<HTMLElement>(
          "[data-shared-conversations-shortcut]",
        )
      : null;
    const active = value.current.control;
    const target = active
      ? Array.from(
          container.current.querySelectorAll<HTMLElement>(
            "[data-file-control]",
          ),
        ).find((el) => el.dataset.fileControl === active)
      : undefined;
    if (
      (restoreFocus.current || returnToConversations) &&
      document.activeElement?.getAttribute("role") !== "tab"
    ) {
      (shortcut ?? target ?? heading.current)?.focus({ preventScroll: true });
    }
    if (returnToConversations) {
      const state = { ...history.state };
      delete state.sharedConversationsReturnFocus;
      history.replaceState(state, "");
    }
    container.current.scrollTop = value.current.scroll;
  }, [view, scope, source, ready, searchMode]);
  return { view, save, container, heading, openCurrentFolder };
}
