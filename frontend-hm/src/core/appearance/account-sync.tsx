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

const RETRY_MS = 5000;
const writesByOwner = new Map<string, Promise<Response>>();

export function ThemeAccountSync({ owner }: { owner?: string }) {
  const restore = useNamedThemeState()?.restore;
  useEffect(() => {
    if (!owner || !restore) return;
    const account = owner;
    const apply = restore;
    const url = `${getBackendBaseURL()}/api/v1/auth/preferences`;
    const headers = { "X-Expected-User-Id": account };
    const abort = new AbortController();
    let active = true;
    let running = false;
    let loaded = false;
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
        while (selection && active) {
          const write = fetch(url, {
            method: "PATCH",
            credentials: "include",
            headers: {
              ...headers,
              ...getCsrfHeaders(),
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ theme_id: selection }),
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
          loaded = true;
          selection = pendingTheme(account);
        }
        if (!active || loaded) return;

        const response = await fetch(url, {
          credentials: "include",
          headers,
          signal: abort.signal,
        });
        if (!response.ok) {
          if (response.status >= 500) throw Error("Preferences unavailable");
          return;
        }
        const value = (await response.json()) as { theme_id?: unknown };
        if (!active) return;
        if (pendingTheme(account))
          retry = window.setTimeout(() => void sync(), 0);
        else apply(typeof value.theme_id === "string" ? value.theme_id : null);
        loaded = true;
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
    window.addEventListener("storage", wake);
    void sync();
    return () => {
      active = false;
      abort.abort();
      window.clearTimeout(retry);
      window.removeEventListener(THEME_SELECTED, wake);
      window.removeEventListener("online", wake);
      window.removeEventListener("storage", wake);
    };
  }, [owner, restore]);

  return null;
}
