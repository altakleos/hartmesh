import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";

function createReadStatus() {
  let failed = false;
  const listeners = new Set<() => void>();

  return {
    failed: () => failed,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    setFailed: (next: boolean) => {
      if (failed === next) return;
      failed = next;
      for (const listener of listeners) listener();
    },
  };
}

const statuses = new WeakMap<
  QueryClient,
  ReturnType<typeof createReadStatus>
>();

const olderStatuses = new WeakMap<
  QueryClient,
  ReturnType<typeof createReadStatus>
>();
export function recentChatReadStatus(client: QueryClient, older = false) {
  const store = older ? olderStatuses : statuses;
  let status = store.get(client);
  if (!status) {
    status = createReadStatus();
    store.set(client, status);
  }
  return status;
}

export function useRecentChatReadStatus(older = false) {
  const { subscribe, failed, setFailed } = recentChatReadStatus(
    useQueryClient(),
    older,
  );
  return {
    readFailed: useSyncExternalStore(subscribe, failed, () => false),
    setFailed,
  };
}
