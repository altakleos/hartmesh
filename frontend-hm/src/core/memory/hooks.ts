import {
  focusManager,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";

import { clearMemory } from "./api";
import { MemoryItemList } from "./item-list";
import { listMemoryItems } from "./items";
import type { MemoryList, MemoryListQuery } from "./types";

const COUNT_KEY = ["memory", "count"];
/** A 503 means the server already tried and could not; the person has
    "Try again". Other failures are retried. */
const retry = (failures: number, error: Error) =>
  failures < 3 && (error as { status?: number }).status !== 503;

/** How many items the person's memory holds, without reading them. */
export function useMemoryCount() {
  const { data, error } = useQuery({
    queryKey: COUNT_KEY,
    queryFn: async () => (await listMemoryItems({ limit: 1 })).total,
    retry,
  });
  return { total: data, error };
}

/** The list's numbers are newer than a count that is still being read. */
function keepCount(client: QueryClient) {
  return (total: number) => {
    void client.cancelQueries({ queryKey: COUNT_KEY, exact: true });
    client.setQueryData(COUNT_KEY, total);
  };
}

/** A list that reads for as long as the component is there. */
export function useItemList(
  read: (query: MemoryListQuery) => Promise<MemoryList>,
  onTotal?: (total: number) => void,
) {
  const [list] = useState(() => new MemoryItemList(read, onTotal));
  const state = useSyncExternalStore(
    list.subscribe,
    list.getSnapshot,
    list.getSnapshot,
  );
  useEffect(() => {
    list.start();
    const stop = focusManager.subscribe((focused) => {
      if (focused) list.refocus();
    });
    return () => {
      stop();
      list.dispose();
    };
  }, [list]);
  return [state, list] as const;
}

let reads = 0;

export function useMemoryItems() {
  const client = useQueryClient();
  return useItemList(
    (query) =>
      client.fetchQuery({
        queryKey: ["memory", "items", ++reads],
        queryFn: () => listMemoryItems(query),
        retry,
        gcTime: 0,
      }),
    keepCount(client),
  );
}

export function useClearMemory() {
  return useMutation({ mutationFn: () => clearMemory() });
}
