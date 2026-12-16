"use client";

import { useEffect } from "react";

import { getCsrfHeaders } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import {
  pendingTheme,
  rememberPendingTheme,
  THEME_SELECTED,
  useNamedThemeState,
} from "./context";
import { validId } from "./id";
import { loadCatalogue, loadRecord } from "./installed";

const RETRY_MS = 5000;
const writesByOwner = new Map<string, Promise<Response>>();

export function ThemeAccountSync({ owner }: { owner?: string }) {
  const { restore, session, list, setDesired } = useNamedThemeState() ?? {};
  useEffect(() => {
    if (!owner || !restore || !session || !list || !setDesired) return;
    session(true);
    const abort = new AbortController();
    const { signal } = abort;
    let serial = 0;
    let catalogueVersion = 0;
    function cancel() {
      serial++;
    }
    const refresh = () => {
      const ticket = ++serial;
      const version = ++catalogueVersion;
      const catalogue = loadCatalogue(signal).catch(() => undefined);
      // Do not let the chooser snapshot a previous account while the
      // signed-in selection is still arriving.
      const selectionReady = (async () => {
        let selection: unknown = pendingTheme(owner);
        if (selection !== "" && !validId(selection)) {
          // With nothing installed or painted there is no choice to resolve.
          // Always revalidate a painted copy, even after the last theme goes.
          if (
            !window.appearance.current &&
            !(await catalogue)?.categories.length
          )
            return;
          if (ticket !== serial || signal.aborted) return;
          const response = await fetch(
            getBackendBaseURL() + "/api/v1/auth/preferences",
            {
              credentials: "include",
              headers: { "X-Expected-User-Id": owner },
              signal,
            },
          );
          if (!response.ok) return;
          selection = ((await response.json()) as { theme_id?: unknown })
            .theme_id;
        }
        const id = validId(selection) ? selection : null;
        if (ticket !== serial || signal.aborted) return;
        setDesired(id);
        let record = await loadRecord(id ?? "default", signal);
        const missing = !!id && !record;
        if (missing) record = await loadRecord("default", signal);
        if (ticket === serial && !signal.aborted) restore(record, id, missing);
      })().catch(() => undefined);
      void Promise.all([catalogue, selectionReady]).then(([data]) => {
        if (data && !signal.aborted && version === catalogueVersion) list(data);
      });
    };
    function external(event: StorageEvent) {
      if (event.key === null || event.key === "appearance-record") cancel();
    }
    function resume(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    refresh();
    window.addEventListener(THEME_SELECTED, cancel);
    window.addEventListener("storage", external);
    window.addEventListener("online", refresh);
    window.addEventListener("pageshow", resume);
    window.addEventListener("focus", refresh);
    return () => {
      abort.abort();
      window.removeEventListener(THEME_SELECTED, cancel);
      window.removeEventListener("storage", external);
      window.removeEventListener("online", refresh);
      window.removeEventListener("pageshow", resume);
      window.removeEventListener("focus", refresh);
      session(false);
    };
  }, [owner, restore, session, list, setDesired]);
  useEffect(() => {
    if (!owner || !restore) return;
    const account = owner;

    const url = `${getBackendBaseURL()}/api/v1/auth/preferences`;
    const headers = { "X-Expected-User-Id": account };

    let active = true;
    let running = false;

    let retry: number | undefined;

    async function sync() {
      if (running || !active) return;
      running = true;
      window.clearTimeout(retry);

      try {
        // An account can remount while a previous write is still being handled.
        // Wait for its outcome before applying a replacement.
        const previous = writesByOwner.get(account);
        if (previous) await previous.catch(() => undefined);

        let selection = pendingTheme(account);
        while ((selection === "" || validId(selection)) && active) {
          const write = fetch(url, {
            method: "PATCH",
            credentials: "include",
            headers: {
              ...headers,
              ...getCsrfHeaders(),
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ theme_id: selection || null }),
          });
          writesByOwner.set(account, write);
          let response: Response;
          try {
            response = await write;
          } finally {
            if (writesByOwner.get(account) === write)
              writesByOwner.delete(account);
          }
          if (!response.ok) {
            if (response.status >= 500) throw Error("Preferences unavailable");
            return;
          }
          if (pendingTheme(account) === selection)
            rememberPendingTheme(account, null);

          selection = pendingTheme(account);
        }
      } catch {
        if (active) retry = window.setTimeout(() => void sync(), RETRY_MS);
      } finally {
        running = false;
      }
    }

    function wake() {
      void sync();
    }

    window.addEventListener(THEME_SELECTED, wake);
    window.addEventListener("online", wake);

    void sync();
    return () => {
      active = false;

      window.clearTimeout(retry);
      window.removeEventListener(THEME_SELECTED, wake);
      window.removeEventListener("online", wake);
    };
  }, [owner, restore]);

  return null;
}
