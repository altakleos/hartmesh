import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { useAuth } from "@/core/auth/AuthProvider";

import { readScheduledTasks } from "./api";

export function useChatDestinations(enabled = true) {
  const user = useAuth(true)?.user;
  const tasks = useQuery({
    queryKey: ["scheduled-tasks", "chat-destinations", user?.id],
    queryFn: ({ signal }) =>
      readScheduledTasks(AbortSignal.any([signal, AbortSignal.timeout(10000)])),
    enabled: enabled && !!user,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const counts = useMemo(() => {
    const ids = new Map<string, number>();

    for (const task of tasks.data ?? []) {
      if (
        task.context_mode === "reuse_thread" &&
        task.thread_id &&
        !["completed", "failed", "cancelled"].includes(task.status)
      )
        ids.set(task.thread_id, (ids.get(task.thread_id) ?? 0) + 1);
    }
    return ids;
  }, [tasks.data]);
  return {
    counts,
    checking: tasks.isFetching,
    failed: tasks.isError && !tasks.data,
  };
}
