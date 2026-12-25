import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { toast } from "sonner";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { listScheduled, type AnyTask } from "@/core/synth-tasks/api";

import {
  acknowledgeScheduledTaskNotice,
  createScheduledTask,
  deleteScheduledTask,
  fetchTaskDestination,
  fetchScheduledTaskRuns,
  fetchScheduledTaskNotices,
  fetchScheduledTasks,
  fetchSchedulerState,
  fetchThreadScheduledTasks,
  pauseScheduledTask,
  resumeScheduledTask,
  triggerScheduledTask,
  updateScheduledTask,
  type ScheduledTaskPayload,
} from "./api";
import { scheduledTaskRefusal } from "./presentation";
import type { ScheduledTaskNotice } from "./types";

function showScheduledTaskError(
  error: Error,
  fallback: string,
  strings: Parameters<typeof scheduledTaskRefusal>[1],
  locale: string,
) {
  const refusal = scheduledTaskRefusal(error, strings, locale);
  if (refusal) {
    toast.error(refusal.sentence, { description: refusal.detail });
  } else {
    toast.error(`${fallback}: ${error.message}`);
  }
}
const noticeQueryKey = (userId: string | undefined) =>
  ["scheduled-tasks", "notices", userId] as const;

export function useScheduledTaskNotices() {
  const { user } = useAuth();
  return useQuery({
    queryKey: noticeQueryKey(user?.id),
    queryFn: ({ signal }) => fetchScheduledTaskNotices(signal),
    enabled: Boolean(user?.id),
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
    staleTime: 15000,
    retry: false,
  });
}

export function useAcknowledgeScheduledTaskNotice({
  showErrorToast = true,
} = {}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const client = useQueryClient();
  const queryKey = noticeQueryKey(user?.id);
  return useMutation({
    mutationFn: acknowledgeScheduledTaskNotice,
    onSuccess: (_result, notice) => {
      client.setQueryData<ScheduledTaskNotice[]>(queryKey, (previous) =>
        previous?.filter((item) => item.id !== notice.id),
      );
      void client.invalidateQueries({ queryKey, exact: true });
    },
    onError: () => {
      if (showErrorToast) toast.error(t.scheduledTasks.notice.dismissFailed);
    },
  });
}

/** The person's own tasks, and with `ofSynths` those of the synths they own as well. */
export function useScheduledTasks(ofSynths = false) {
  return useQuery<AnyTask[]>({
    queryKey: ofSynths
      ? ["scheduled-tasks", "with-synths"]
      : ["scheduled-tasks"],
    queryFn: ({ signal }) =>
      ofSynths ? listScheduled(signal) : fetchScheduledTasks(),
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
  });
}

export function useSchedulerState() {
  return useQuery({
    queryKey: ["scheduler-state"],
    queryFn: fetchSchedulerState,
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
    // A frontend ahead of its Gateway — a rolling upgrade, a tenant not
    // upgraded yet — gets 404 here. Retrying it three times every fifteen
    // seconds for as long as the page is open helps nobody, and the page
    // already stays quiet without an answer.
    retry: false,
  });
}

export function useThreadScheduledTasks(
  threadId: string | null | undefined,
  { poll = false } = {},
) {
  return useQuery({
    queryKey: ["scheduled-tasks", "thread", threadId],
    queryFn: () => fetchThreadScheduledTasks(threadId ?? ""),
    refetchInterval: poll ? 15000 : false,
    refetchIntervalInBackground: false,
    enabled: Boolean(threadId),
  });
}

export function useTaskDestination(threadId: string | null) {
  return useQuery({
    queryKey: ["thread", "task-destination", threadId],
    queryFn: ({ signal }) => fetchTaskDestination(threadId ?? "", signal),
    enabled: Boolean(threadId),
    retry: false,
    refetchOnWindowFocus: false,
  });
}

export function useScheduledTaskRuns(taskId: string | null | undefined) {
  const pageSize = 20;
  return useInfiniteQuery({
    queryKey: ["scheduled-tasks", "runs", taskId],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchScheduledTaskRuns(taskId ?? "", pageSize + 1, pageParam),
    getNextPageParam: (page, _, offset) =>
      page.length > pageSize ? offset + pageSize : undefined,
    select: (data) => data.pages.flatMap((page) => page.slice(0, pageSize)),
    enabled: Boolean(taskId),
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
  });
}

export function useCreateScheduledTask() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: ScheduledTaskPayload) => createScheduledTask(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
    },
  });
}

export function useUpdateScheduledTask(taskId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: Partial<ScheduledTaskPayload>) =>
      updateScheduledTask(taskId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "thread"],
      });
    },
  });
}

export function usePauseScheduledTask({ showErrorToast = true } = {}) {
  const queryClient = useQueryClient();
  const { t, locale } = useI18n();
  return useMutation({
    mutationFn: (taskId: string) => pauseScheduledTask(taskId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "thread"],
      });
    },
    onError: (error: Error) => {
      if (!showErrorToast) return;
      showScheduledTaskError(
        error,
        t.scheduledTasks.errors.pause,
        t.scheduledTasks.refusals,
        locale,
      );
    },
  });
}

export function useResumeScheduledTask({ showErrorToast = true } = {}) {
  const queryClient = useQueryClient();
  const { t, locale } = useI18n();
  return useMutation({
    mutationFn: (taskId: string) => resumeScheduledTask(taskId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "thread"],
      });
    },
    onError: (error: Error) => {
      if (!showErrorToast) return;
      showScheduledTaskError(
        error,
        t.scheduledTasks.errors.resume,
        t.scheduledTasks.refusals,
        locale,
      );
    },
  });
}

export function useTriggerScheduledTask({ showErrorToast = true } = {}) {
  const queryClient = useQueryClient();
  const { t, locale } = useI18n();
  return useMutation({
    mutationFn: (taskId: string) => triggerScheduledTask(taskId),
    onSuccess: (_result, taskId) => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "thread"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "runs", taskId],
      });
    },
    onError: (error: Error) => {
      if (!showErrorToast) return;
      showScheduledTaskError(
        error,
        t.scheduledTasks.errors.trigger,
        t.scheduledTasks.refusals,
        locale,
      );
    },
  });
}

export function useDeleteScheduledTask({ showErrorToast = true } = {}) {
  const queryClient = useQueryClient();
  const { t, locale } = useI18n();
  return useMutation({
    mutationFn: (taskId: string) => deleteScheduledTask(taskId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["scheduled-tasks"] });
      void queryClient.invalidateQueries({
        queryKey: ["scheduled-tasks", "thread"],
      });
    },
    onError: (error: Error) => {
      if (!showErrorToast) return;
      showScheduledTaskError(
        error,
        t.scheduledTasks.errors.delete,
        t.scheduledTasks.refusals,
        locale,
      );
    },
  });
}
