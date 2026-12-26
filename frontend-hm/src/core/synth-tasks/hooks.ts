import {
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

import { listOthersTasks, listTasksOf, markOpened } from "./api";

/** Other people's closed tasks of a synth. A server that has none to tell of counts as none. */
export function useOthersTasks(
  queryKey: QueryKey,
  instance: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey,
    queryFn: async ({ signal }) =>
      (await readAccessible(listOthersTasks(instance, signal))) ?? [],
    enabled,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 5000,
  });
}

/** Reports once to the server that the owner sees what `key` names, as soon as the window is visible. */
export function useOpened(task?: string, key?: string | null) {
  const client = useQueryClient();
  const told = useRef<string>(undefined);
  useEffect(() => {
    if (!task || !key) return;
    async function tell(task: string, key: string) {
      if (document.visibilityState === "hidden" || told.current === key) return;
      told.current = key;
      await stopWaiting(client, key);
      try {
        await markOpened(task, key);
      } catch {
        // It goes on waiting there. The next look at the window reports it again.
        if (told.current === key) told.current = undefined;
      }
      void client.invalidateQueries({ queryKey: ["attention"] });
    }
    const look = () => void tell(task, key);
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [client, task, key]);
}

/**
 * For the owner of a synth, looking at one of its assignments: reports what a
 * task came to as opened, and says whether this is the newest piece of a task
 * that comes again.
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
  useOpened(
    asks ? undefined : tasks.data?.find((task) => task.key === shown)?.id,
    shown,
  );
  return !!tasks.data?.some(
    (task) =>
      task.work_id === record?.id &&
      task.schedule_type !== "once" &&
      !task.withdrawn,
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
