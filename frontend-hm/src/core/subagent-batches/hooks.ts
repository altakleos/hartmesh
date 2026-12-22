import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { GatewayApiError } from "@/core/api/errors";
import { useI18n } from "@/core/i18n/hooks";
import { threadHistoryQueryKey } from "@/core/threads/hooks";
import { runInputsKey } from "@/core/threads/run-inputs";
import { threadTokenUsageQueryKey } from "@/core/threads/token-usage";

import {
  controlSubagentBatch,
  fetchSubagentBatchItems,
  fetchSubagentBatches,
  retrySubagentBatchItem,
  type SubagentBatchRetry,
} from "./api";
import { isActiveSubagentBatch } from "./types";

export const subagentBatchesKey = (threadId: string) =>
  ["subagent-batches", threadId] as const;
export const subagentBatchItemsKey = (threadId: string, batchId: string) =>
  [...subagentBatchesKey(threadId), batchId, "items"] as const;
const SUBAGENT_BATCH_ITEMS_PAGE_SIZE = 100;

export function useSubagentBatches(
  threadId: string,
  options: { enabled?: boolean; polling?: boolean } = {},
) {
  const queryClient = useQueryClient();
  const observed = useRef({
    threadId,
    runs: new Set<string>(),
    usage: undefined as string | undefined,
  });
  const query = useQuery({
    queryKey: subagentBatchesKey(threadId),
    queryFn: () => fetchSubagentBatches(threadId),
    enabled: options.enabled !== false && Boolean(threadId),
    refetchInterval: (query) => {
      if (options.polling === false) return false;
      return query.state.data?.some(isActiveSubagentBatch) ? 2000 : 15000;
    },
    refetchIntervalInBackground: false,
  });
  useEffect(() => {
    if (observed.current.threadId !== threadId) {
      observed.current = {
        threadId,
        runs: new Set<string>(),
        usage: undefined,
      };
    }
    if (options.enabled === false) return;
    const usage = query.data
      ?.map((batch) => `${batch.id}:${JSON.stringify(batch.counts ?? null)}`)
      .join("|");
    if (usage !== undefined && usage !== observed.current.usage) {
      const known = observed.current.usage !== undefined;
      observed.current.usage = usage;
      if (known)
        void queryClient.invalidateQueries({
          queryKey: threadTokenUsageQueryKey(threadId),
        });
    }
    const newRuns =
      query.data?.flatMap((batch) =>
        batch.continuation_run_id &&
        !observed.current.runs.has(batch.continuation_run_id)
          ? [batch.continuation_run_id]
          : [],
      ) ?? [];
    if (!newRuns.length) return;
    for (const runId of newRuns) observed.current.runs.add(runId);
    void queryClient.invalidateQueries({ queryKey: ["thread", threadId] });
    void queryClient.invalidateQueries({ queryKey: runInputsKey(threadId) });
    void queryClient.invalidateQueries({
      queryKey: threadHistoryQueryKey(threadId),
    });
  }, [options.enabled, query.data, queryClient, threadId]);
  return query;
}

export function useSubagentBatchItems(
  threadId: string,
  batchId: string,
  options: { enabled?: boolean; polling?: boolean } = {},
) {
  return useInfiniteQuery({
    queryKey: subagentBatchItemsKey(threadId, batchId),
    queryFn: ({ pageParam }) =>
      fetchSubagentBatchItems(threadId, batchId, {
        offset: pageParam,
        limit: SUBAGENT_BATCH_ITEMS_PAGE_SIZE,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) =>
      lastPage.length === SUBAGENT_BATCH_ITEMS_PAGE_SIZE
        ? allPages.reduce((total, page) => total + page.length, 0)
        : undefined,
    enabled: options.enabled !== false && Boolean(threadId) && Boolean(batchId),
    // React Query refetches every loaded infinite page. Keep live polling for
    // the bounded first page, then stop automatic fan-out after the user loads
    // more; window-focus/manual invalidation still refreshes the loaded pages.
    refetchInterval: (query) => {
      if (options.polling === false) return false;
      return (query.state.data?.pages.length ?? 0) <= 1 ? 3000 : false;
    },
    refetchIntervalInBackground: false,
  });
}

export function useControlSubagentBatch(threadId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      batchId,
      action,
    }: {
      batchId: string;
      action: "pause" | "resume" | "cancel";
    }) => controlSubagentBatch(threadId, batchId, action),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: subagentBatchesKey(threadId) }),
    onError: (error: Error) => toast.error(error.message),
  });
}

export function useRetrySubagentBatchItem(threadId: string, batchId: string) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: SubagentBatchRetry) =>
      retrySubagentBatchItem(threadId, batchId, request),
    retry: false,
    // A conflict or lost response can mean another attempt already ran.
    // This prefix refetches the summary and every loaded page of items.
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: subagentBatchesKey(threadId) }),
    onError: (error: Error) =>
      toast.error(
        error instanceof GatewayApiError &&
          error.code === "batch_item_retry_conflict"
          ? t.interruptedReply.retryConflict
          : error.message,
      ),
  });
}
