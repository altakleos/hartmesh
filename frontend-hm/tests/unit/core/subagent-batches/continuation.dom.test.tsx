import { afterEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { toast } from "sonner";

import { GatewayApiError } from "@/core/api/errors";
import { interruptedReplyEn } from "@/core/i18n/locales/interrupted-reply";
import { interruptedReplyZh } from "@/core/i18n/locales/interrupted-reply-zh";
import {
  fetchSubagentBatchItems,
  retrySubagentBatchItem,
} from "@/core/subagent-batches/api";
import {
  subagentBatchesKey,
  useRetrySubagentBatchItem,
  useSubagentBatchItems,
  useSubagentBatches,
} from "@/core/subagent-batches/hooks";
import type {
  SubagentBatch,
  SubagentBatchItem,
} from "@/core/subagent-batches/types";
import { threadHistoryQueryKey, useThreadRuns } from "@/core/threads/hooks";
import { runInputsKey } from "@/core/threads/run-inputs";
import { threadTokenUsageQueryKey } from "@/core/threads/token-usage";

const api = rs.hoisted(() => ({
  locale: "en-US",
  batches: [] as SubagentBatch[],
  runs: [] as Array<{ run_id: string; status: string }>,
}));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({
    t: {
      interruptedReply:
        api.locale === "zh-CN" ? interruptedReplyZh : interruptedReplyEn,
    },
  }),
}));
rs.mock("@/core/api", () => ({
  getAPIClient: () => ({ runs: { list: async () => api.runs } }),
}));
rs.mock("@/core/subagent-batches/api", () => ({
  fetchSubagentBatches: async () => api.batches,
  controlSubagentBatch: rs.fn(),
  fetchSubagentBatchItemDetail: rs.fn(),
  fetchSubagentBatchItems: rs.fn(),
  retrySubagentBatchItem: rs.fn(),
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  for (const client of clients.splice(0)) client.clear();
});

test("a newly admitted follow-up is discovered before Run inputs open", async () => {
  api.batches = [];
  api.runs = [];
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  client.setQueryData(runInputsKey("thread"), {
    items: [],
    active_run_id: null,
  });
  const invalidate = rs.spyOn(client, "invalidateQueries");
  const { result, rerender } = renderHook(
    () => ({
      batches: useSubagentBatches("thread", { polling: false }),
      runs: useThreadRuns("thread"),
    }),
    {
      wrapper: ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children),
    },
  );
  await waitFor(() => expect(result.current.runs.data).toEqual([]));
  await waitFor(() => expect(result.current.batches.isSuccess).toBe(true));
  api.runs = [{ run_id: "follow-up", status: "pending" }];
  api.batches = [
    {
      id: "batch",
      status: "completed",
      continuation_status: "dispatched",
      continuation_run_id: "follow-up",
    } as SubagentBatch,
  ];
  await act(async () => {
    await client.invalidateQueries({ queryKey: subagentBatchesKey("thread") });
  });
  await waitFor(() => expect(result.current.runs.data).toEqual(api.runs));
  expect(invalidate).toHaveBeenCalledWith({
    queryKey: threadHistoryQueryKey("thread"),
  });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: runInputsKey("thread") });
  const calls = invalidate.mock.calls.length;
  rerender();
  expect(invalidate.mock.calls).toHaveLength(calls);
  expect(client.getQueryData(runInputsKey("thread"))).toEqual({
    items: [],
    active_run_id: null,
  });
});

test("thread usage is refetched when batch items finish without a follow-up", async () => {
  const counts = (succeeded: number, running: number) => ({
    pending: 0,
    queued: 0,
    leased: 0,
    running,
    succeeded,
    failed: 0,
    cancelled: 0,
  });
  api.batches = [
    { id: "batch", status: "running", counts: counts(0, 2) } as SubagentBatch,
  ];
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const invalidate = rs.spyOn(client, "invalidateQueries");
  const { result, rerender } = renderHook(
    () => useSubagentBatches("thread", { polling: false }),
    {
      wrapper: ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children),
    },
  );
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  const usageKey = { queryKey: threadTokenUsageQueryKey("thread") };
  // The first load is what the usage query already reflects.
  expect(invalidate).not.toHaveBeenCalledWith(usageKey);

  api.batches = [
    { id: "batch", status: "completed", counts: counts(2, 0) } as SubagentBatch,
  ];
  await act(async () => {
    await client.invalidateQueries({ queryKey: subagentBatchesKey("thread") });
  });
  await waitFor(() => expect(invalidate).toHaveBeenCalledWith(usageKey));
  const calls = invalidate.mock.calls.length;
  rerender();
  expect(invalidate.mock.calls).toHaveLength(calls);
});

test("a stale retry refreshes every loaded page without repeating the mutation", async () => {
  const client = new QueryClient();
  clients.push(client);
  const fetchItems = rs.mocked(fetchSubagentBatchItems);
  const failure = {
    id: "last",
    status: "failed",
    retry_token: "old",
  } as SubagentBatchItem;
  const current = {
    ...failure,
    retry_token: "new",
    stop_reason: "model_stream_interrupted",
  };
  const firstPage = Array.from(
    { length: 100 },
    (_, i) => ({ id: String(i) }) as SubagentBatchItem,
  );
  fetchItems
    .mockResolvedValueOnce(firstPage)
    .mockResolvedValueOnce([failure])
    .mockResolvedValueOnce(firstPage)
    .mockResolvedValueOnce([current]);
  const retry = rs.mocked(retrySubagentBatchItem);
  retry.mockRejectedValueOnce(new Error("This item changed."));
  const { result } = renderHook(
    () => ({
      items: useSubagentBatchItems("thread", "batch", { polling: false }),
      retry: useRetrySubagentBatchItem("thread", "batch"),
    }),
    {
      wrapper: ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children),
    },
  );
  await waitFor(() => expect(result.current.items.hasNextPage).toBe(true));
  await act(async () => {
    await result.current.items.fetchNextPage();
  });
  await waitFor(() =>
    expect(result.current.items.data?.pages[1]).toEqual([failure]),
  );
  const request = {
    itemId: "last",
    retryToken: "old",
    confirmInterruption: false,
  };
  act(() => result.current.retry.mutate(request));
  await waitFor(() =>
    expect(result.current.items.data?.pages[1]).toEqual([current]),
  );
  expect(retry).toHaveBeenCalledTimes(1);
  expect(retry).toHaveBeenCalledWith("thread", "batch", request);
  expect(fetchItems.mock.calls.map(([, , params]) => params?.offset)).toEqual([
    0, 100, 0, 100,
  ]);
});

test.each([
  [
    "en-US",
    "This item could not be retried. Check the latest result before trying again.",
  ],
  ["zh-CN", "未能重试这一项。请先查看最新结果，再决定是否重试。"],
])("shows a stale retry warning in %s", async (locale, warning) => {
  api.locale = locale;
  const notification = rs.spyOn(toast, "error");
  const client = new QueryClient();
  clients.push(client);
  rs.mocked(retrySubagentBatchItem).mockRejectedValueOnce(
    new GatewayApiError(
      "Failed to retry subagent batch item",
      "batch_item_retry_conflict",
      "Server detail",
      {},
    ),
  );
  try {
    const { result } = renderHook(
      () => useRetrySubagentBatchItem("thread", "batch"),
      {
        wrapper: ({ children }: { children: ReactNode }) =>
          createElement(QueryClientProvider, { client }, children),
      },
    );
    act(() =>
      result.current.mutate({
        itemId: "item",
        retryToken: "old",
        confirmInterruption: false,
      }),
    );
    await waitFor(() => expect(notification).toHaveBeenCalledWith(warning));
  } finally {
    notification.mockRestore();
    api.locale = "en-US";
  }
});
