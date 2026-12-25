"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";

import { getCsrfHeaders } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

function storageKey(account: string) {
  return `first-completed-reply:${account}`;
}

function hasLocalReply(account: string) {
  try {
    return localStorage.getItem(storageKey(account)) === "true";
  } catch {
    return false;
  }
}

export function useFirstReply(
  account: string | undefined,
  readPreference: boolean,
) {
  const client = useQueryClient();
  const key = useMemo(() => ["first-completed-reply", account], [account]);
  const url = `${getBackendBaseURL()}/api/v1/auth/preferences`;
  const headers = useMemo(
    () => ({ "X-Expected-User-Id": account ?? "" }),
    [account],
  );
  const { data } = useQuery({
    queryKey: key,
    enabled: !!account && readPreference,
    queryFn: async ({ signal }) => {
      if (!account || hasLocalReply(account)) return true;
      let unread = false;
      try {
        // Preferences are optional on older gateways.
        const response = await fetch(url, {
          headers,
          credentials: "include",
          signal,
        });
        if (response.ok) {
          const preference = (await response.json()) as {
            first_reply_completed?: boolean;
          };
          if (preference.first_reply_completed === true) return true;
        } else unread = true;
      } catch {
        // Older gateways or browsers without an available connection use the local marker.
        unread = true;
      }
      return hasLocalReply(account) || (unread ? "unknown" : false);
    },
    staleTime: Infinity,
    retry: false,
  });
  const remember = useCallback(() => {
    if (!account || client.getQueryData(key) === true) return;
    try {
      localStorage.setItem(storageKey(account), "true");
    } catch {
      // The authenticated preference may still be writable.
    }
    void client.cancelQueries({ queryKey: key });
    client.setQueryData(key, true);
    void fetch(url, {
      method: "PATCH",
      headers: {
        ...headers,
        ...getCsrfHeaders(),
        "Content-Type": "application/json",
      },
      credentials: "include",
      body: JSON.stringify({ first_reply_completed: true }),
    }).catch(() => undefined);
  }, [account, client, headers, key, url]);
  return {
    isFirstVisit: !account || data === false || data === "unknown",
    /** Known to have had no answer yet; unknown is not new. */
    isNewPerson: data === false,
    /** The answer to that has been read, or could not be. */
    isRead: data !== undefined,
    remember,
  };
}
