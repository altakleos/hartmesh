import { useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useRef, useState } from "react";

import {
  InstanceApiError,
  listWork,
  type WorkPageRequest,
  type WorkRecord,
  type WorkCapacity,
} from "@/core/agent-instances/api";
import { readAccessible } from "@/core/attention/read";
import { listAllOf, type SynthTask } from "@/core/synth-tasks/api";

interface List {
  active: WorkRecord[];
  done: WorkRecord[];
  capacity?: WorkCapacity;
  total: number;
  cursor: string | null;
  failed?: WorkPageRequest;
  restart?: boolean;
  finishedRead: boolean;
  /** Those at set times, where synths have them. */
  tasks?: SynthTask[];
}

async function unfinished(
  read: typeof listAllOf,
  instance: string,
  signal: AbortSignal,
) {
  const work: WorkRecord[] = [];
  let tasks: SynthTask[] | undefined;
  let cursor: string | null = null;
  for (;;) {
    const page = await read(
      instance,
      { state: "unfinished", limit: 100, cursor },
      signal,
    );
    work.push(...page.work);
    tasks ??= page.tasks;
    if (!page.next_cursor) return { ...page, work, tasks };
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

// A poll can miss more than a page of completions. Read up to an existing
// row before splicing in the retained tail, or rebuild the whole visible
// window from a fresh position after the service rejects an old cursor.
async function finishedWindow(
  read: typeof listAllOf,
  instance: string,
  previous: WorkRecord[] | undefined,
  extendBy = 0,
  signal?: AbortSignal,
) {
  const ids = new Set(previous?.map((row) => row.id));
  const work: WorkRecord[] = [];
  const target = (previous?.length ?? 0) + extendBy;
  let cursor: string | null = null;
  let total: number | undefined;
  for (;;) {
    const limit = extendBy
      ? Math.min(100, target - work.length)
      : cursor
        ? 20
        : first.limit;
    const page = await read(
      instance,
      { state: "finished", cursor, limit },
      signal,
    );
    total = page.total ?? total;
    const next = page.next_cursor ?? null;
    const overlap = extendBy
      ? -1
      : page.work.findIndex((row) => ids.has(row.id));
    if (cursor && overlap >= 0) {
      // This cursor is past the overlap. The retained tail still owns its cursor.
      work.push(...page.work.slice(0, overlap));
      return { work, total, next_cursor: next };
    }
    work.push(...page.work);
    if (!next || (extendBy ? work.length >= target : !previous || overlap >= 0))
      return { work, total, next_cursor: next };
    cursor = next;
  }
}

// Somebody can close a task that was open to everyone. Then it has to go from
// what is shown, so everything on the screen comes from the server each time.
async function finishedAgain(
  read: typeof listAllOf,
  instance: string,
  previous: WorkRecord[] | undefined,
  signal: AbortSignal,
) {
  const ids = new Set(previous?.map((row) => row.id));
  const work: WorkRecord[] = [];
  const size = Math.max(previous?.length ?? 0, first.limit);
  let missing = size;
  let cursor: string | null = null;
  let total: number | undefined;
  for (;;) {
    const page = await read(
      instance,
      { state: "finished", cursor, limit: Math.min(100, missing) },
      signal,
    );
    work.push(...page.work);
    total = page.total ?? total;
    cursor = page.next_cursor ?? null;
    // What ended since stands above the others and pushes none of them out.
    const above = work.findIndex((row) => ids.has(row.id));
    missing = size + Math.max(above, 0) - work.length;
    if (!cursor || missing <= 0) return { work, total, next_cursor: cursor };
  }
}

export function useAssignmentList(
  key: QueryKey,
  instance: string,
  enabled: boolean,
  withTasks = false,
) {
  const client = useQueryClient();
  const queryKey = [...key, "list", withTasks];
  const read: typeof listAllOf = withTasks ? listAllOf : listWork;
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
      const cached = client.getQueryData<List>(queryKey);
      const shown = cached?.finishedRead ? cached.done : undefined;
      const [pending, finished] = await Promise.allSettled([
        readAccessible(unfinished(read, instance, signal)),
        readAccessible(
          withTasks
            ? finishedAgain(read, instance, shown, signal)
            : finishedWindow(read, instance, shown, 0, signal),
        ),
      ]);
      if (finished.status === "fulfilled" && !finished.value) return null;
      if (pending.status === "rejected") throw pending.reason;
      if (!pending.value) return null;
      const page = pending.value;
      const active = unique(page.work);
      const old = client.getQueryData<List>(queryKey);
      const head = finished.status === "fulfilled" ? finished.value : undefined;
      const done = unique(
        [
          ...(head?.work ?? []),
          ...(head && withTasks ? [] : (old?.done ?? [])),
        ],
        active,
      );
      const expanded = old?.done.some((row) => done.includes(row));
      const cursor = expanded && old ? old.cursor : (head?.next_cursor ?? null);
      return {
        active,
        done,
        capacity: page.work_capacity,
        total: head?.total ?? old?.total ?? done.length,
        cursor,
        failed: !old?.failed?.cursor
          ? head
            ? undefined
            : first
          : head && withTasks
            ? // It goes on where the list ends now.
              cursor
              ? { ...old.failed, cursor }
              : undefined
            : old.failed,
        restart: old?.restart,
        finishedRead: !!head || !!old?.finishedRead,
        tasks: withTasks ? (page.tasks ?? []) : undefined,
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
    let restart = data.restart;
    try {
      if (data.failed && !data.failed.cursor) {
        // Retry the entire scan. Its rows precede the visible ones.
        await query.refetch({ cancelRefetch: false });
        return;
      }
      const page = await readAccessible(
        (async () => {
          if (!restart) {
            try {
              return await read(instance, request);
            } catch (error) {
              if (
                !(
                  request.cursor &&
                  error instanceof InstanceApiError &&
                  error.status === 422
                )
              )
                throw error;
              restart = true;
            }
          }
          return finishedWindow(read, instance, data.done, request.limit);
        })(),
      );
      if (!page) {
        client.setQueryData(queryKey, null);
        return;
      }
      // What is being read again would end where the list ended before.
      if (withTasks) await client.cancelQueries({ queryKey });
      client.setQueryData<List>(
        queryKey,
        (old) =>
          old && {
            ...old,
            done: unique(
              restart
                ? [...page.work, ...old.done]
                : [...old.done, ...page.work],
              old.active,
            ),
            cursor: page.next_cursor ?? null,
            total: page.total ?? old.total,
            failed: undefined,
            restart: undefined,
          },
      );
    } catch {
      client.setQueryData<List>(
        queryKey,
        (old) => old && { ...old, failed: request, restart },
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
