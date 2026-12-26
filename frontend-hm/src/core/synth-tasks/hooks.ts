import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type QueryClient,
  type QueryKey,
} from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import type { WorkRecord } from "@/core/agent-instances/api";
import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { stopWaiting } from "@/core/attention/entries";
import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSynthTasks } from "@/core/features/hooks";

import {
  listOthersTasks,
  listTasksOf,
  markOpened,
  type OthersPage,
  type SwitchOf,
} from "./api";

/**
 * Other people's closed tasks of a synth, and all pages of them that were asked
 * for again each time. A server that has none to tell of counts as none.
 */
export function useOthersTasks(
  queryKey: QueryKey,
  instance: string,
  enabled: boolean,
) {
  return useInfiniteQuery({
    queryKey,
    queryFn: async ({ pageParam, signal }) =>
      (await readAccessible(listOthersTasks(instance, pageParam, signal))) ?? {
        tasks: [],
        next_cursor: null,
      },
    initialPageParam: null as string | null,
    getNextPageParam: ({ next_cursor }) => next_cursor,
    enabled,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 5000,
  });
}

/**
 * On which page of them a task stands that the reader has the address of; null
 * where none has it, as with one that is over. Looked for once.
 */
export function useOthersPage(
  instance: string,
  task: string | null,
  enabled: boolean,
) {
  const { user } = useAuth();
  return useQuery({
    queryKey: ["others-page", user?.id, instance, task],
    queryFn: async ({ signal }) => {
      let cursor: string | null = null;
      for (let page = 0; ; page++) {
        const read: OthersPage | null = await readAccessible(
          listOthersTasks(instance, cursor, signal),
        );
        if (read?.tasks.some(({ id }) => id === task)) return page;
        cursor = read?.next_cursor ?? null;
        if (!cursor) return null;
      }
    },
    enabled: enabled && !!task,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchInterval: ({ state }) => (state.status === "error" ? 5000 : false),
  });
}

/** Reports once to the server that the reader sees what `key` names, as soon as the window is visible. */
export function useOpened(of?: SwitchOf, key?: string | null) {
  const client = useQueryClient();
  const told = useRef<string>(undefined);
  const target = of && JSON.stringify(of);
  useEffect(() => {
    if (!target || !key) return;
    async function tell(of: SwitchOf, key: string) {
      if (document.visibilityState === "hidden" || told.current === key) return;
      told.current = key;
      await stopWaiting(client, key);
      try {
        await markOpened(of, key);
      } catch {
        // It goes on waiting there. The next look at the window reports it again.
        if (told.current === key) told.current = undefined;
      }
      void client.invalidateQueries({ queryKey: ["attention"] });
    }
    const seen = JSON.parse(target) as SwitchOf;
    const look = () => void tell(seen, key);
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [client, target, key]);
}

/**
 * For whoever looks at one assignment of a synth: reports how it ended as
 * opened, where that waits for them, and says to the synth's owner whether this
 * is the newest piece of a task that comes again.
 */
export function useTaskOf(
  instance: SynthDetail,
  record: WorkRecord | null | undefined,
) {
  const { user } = useAuth();
  const open = useSynthTasks();
  // The server names what was reported, and else the attempt that ended.
  const shown = record?.outcome?.id ?? record?.attempt?.id;
  const tasks = useQuery({
    queryKey: ["synth-tasks", user?.id, instance.id, record?.id, shown],
    queryFn: ({ signal }) => readAccessible(listTasksOf(instance.id, signal)),
    enabled: open && !!shown && isOwner(instance),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    // The scheduler takes note of an end a little later than the assignment.
    refetchInterval: ({ state: { data } }) =>
      data?.some((task) => task.work_id === record?.id && task.key !== shown)
        ? 10_000
        : false,
  });
  // A question waits until it is answered, not until it is seen.
  const asks = !!record?.human_input_request_id;
  const timed = tasks.data?.find((task) => task.key === shown);
  const news = open ? record?.news_key : null;
  useOpened(
    asks
      ? undefined
      : news
        ? { instance: instance.id, work: record!.id }
        : timed && { task: timed.id },
    news ?? shown,
  );
  const of = tasks.data?.find((task) => task.work_id === record?.id);
  return (
    of && { repeats: of.schedule_type !== "once", withdrawn: !!of.withdrawn }
  );
}

const REPEATING = "repeating";

/**
 * Whether a synth has a task that repeats. Undefined until that was read, null
 * as long as no synth can be given one here. Where reading again fails the last
 * answer stays; with none to go by it is "unknown".
 */
export function useHasRepeating(synth: string, asked: boolean) {
  const { user } = useAuth();
  const open = useSynthTasks();
  const tasks = useQuery({
    queryKey: ["synth-tasks", user?.id, synth, REPEATING],
    queryFn: ({ signal }) => listTasksOf(synth, signal),
    enabled: open && asked && !!user,
    retry: false,
    staleTime: 0,
  });
  if (!open) return null;
  if (!tasks.data) return tasks.isError ? "unknown" : undefined;
  return tasks.data.some(
    (task) => task.schedule_type !== "once" && !task.withdrawn,
  );
}

/** After a task was given: the answer from before it would invite a second one. */
export function forgetRepeating(client: QueryClient) {
  client.removeQueries({
    predicate: ({ queryKey }) =>
      queryKey[0] === "synth-tasks" && queryKey[3] === REPEATING,
  });
}
