import { useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useRef, useState } from "react";

import {
  listWork,
  type WorkPageRequest,
  type WorkRecord,
  type WorkCapacity,
} from "@/core/agent-instances/api";
import { readAccessible } from "@/core/attention/read";

interface List {
  active: WorkRecord[];
  done: WorkRecord[];
  capacity?: WorkCapacity;
  total: number;
  cursor: string | null;
  failed?: WorkPageRequest;
}

async function unfinished(instance: string, signal: AbortSignal) {
  const work: WorkRecord[] = [];
  let cursor: string | null = null;
  for (;;) {
    const page = await listWork(
      instance,
      { state: "unfinished", limit: 100, cursor },
      signal,
    );
    work.push(...page.work);
    if (!page.next_cursor) return { ...page, work };
    cursor = page.next_cursor;
  }
}

function unique(rows: WorkRecord[], exclude: WorkRecord[] = []) {
  const seen = new Set(exclude.map((row) => row.id));
  return rows.filter((row) => {
    if (seen.has(row.id)) return false;
    seen.add(row.id);
    return true;
  });
}

const first: WorkPageRequest = { state: "finished", limit: 5, cursor: null };

export function useAssignmentList(
  key: QueryKey,
  instance: string,
  enabled: boolean,
) {
  const client = useQueryClient();
  const queryKey = [...key, "list"];
  const lock = useRef(false);
  const [loadingOlder, setLoading] = useState(false);
  const query = useQuery<List | null>({
    queryKey,
    enabled,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 5000,
    queryFn: async ({ signal }) => {
      // Publish both groups together, even when a scan needs several pages.
      const [pending, finished] = await Promise.allSettled([
        readAccessible(unfinished(instance, signal)),
        readAccessible(listWork(instance, first, signal)),
      ]);
      if (finished.status === "fulfilled" && !finished.value) return null;
      if (pending.status === "rejected") throw pending.reason;
      if (!pending.value) return null;
      const page = pending.value;
      const active = unique(page.work);
      const old = client.getQueryData<List>(queryKey);
      const head = finished.status === "fulfilled" ? finished.value : undefined;
      const done = unique(
        [...(head?.work ?? []), ...(old?.done ?? [])],
        active,
      );
      const expanded = old?.done.some((row) => done.includes(row));
      return {
        active,
        done,
        capacity: page.work_capacity,
        total: head?.total ?? old?.total ?? done.length,
        cursor: expanded && old ? old.cursor : (head?.next_cursor ?? null),
        failed: old?.failed?.cursor ? old.failed : head ? undefined : first,
      };
    },
  });
  const data = query.data;
  async function showOlder() {
    if (lock.current || !data) return;
    lock.current = true;
    setLoading(true);
    const request = data.failed ?? {
      state: "finished",
      limit: data.done.length < 25 ? 5 : 20,
      cursor: data.cursor,
    };
    try {
      const page = await readAccessible(listWork(instance, request));
      if (!page) {
        client.setQueryData(queryKey, null);
        return;
      }
      client.setQueryData<List>(
        queryKey,
        (old) =>
          old && {
            ...old,
            done: unique([...old.done, ...page.work], old.active),
            cursor: page.next_cursor ?? null,
            total: page.total ?? old.total,
            failed: undefined,
          },
      );
    } catch {
      client.setQueryData<List>(
        queryKey,
        (old) => old && { ...old, failed: request },
      );
    } finally {
      lock.current = false;
      setLoading(false);
    }
  }
  return {
    ...query,
    rows: data ? [...data.active, ...data.done] : [],
    loadingOlder,
    showOlder,
  };
}
