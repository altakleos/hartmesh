import { afterEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/core/memory/items", () => ({
  ...rs.requireActual<typeof itemsApi>("@/core/memory/items"),
  listMemoryItems: rs.fn(),
}));

import { useMemoryCount, useMemoryItems } from "@/core/memory/hooks";
import * as itemsApi from "@/core/memory/items";
import type { MemoryList } from "@/core/memory/types";

import { inventedItems } from "../../../fixtures/memory-stand-in";

const items = inventedItems(3);
const list = (total: number): MemoryList => ({
  items: items.slice(0, total),
  found: total,
  total,
  limit: 5000,
  full: [],
  next: null,
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  for (const client of clients.splice(0)) client.clear();
  rs.resetAllMocks();
});

function mount<T>(hook: () => T) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0 } },
  });
  clients.push(client);
  return renderHook(hook, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

test("the number is read with one entry, not with the memory", async () => {
  rs.mocked(itemsApi.listMemoryItems).mockResolvedValue(list(3));
  const { result } = mount(() => useMemoryCount());
  await waitFor(() => expect(result.current.total).toBe(3));
  expect(rs.mocked(itemsApi.listMemoryItems).mock.calls).toEqual([
    [{ limit: 1 }],
  ]);
});

test("a count read before a confirmed removal cannot undo it", async () => {
  const late = deferred<MemoryList>();
  let counts = 0;
  rs.mocked(itemsApi.listMemoryItems).mockImplementation((query) => {
    if (query.limit === 100) return Promise.resolve(list(3));
    // The first count is slow and old; the later one is after the removal.
    return ++counts === 1 ? late.promise : Promise.resolve(list(2));
  });
  const { result } = mount(() => ({
    count: useMemoryCount(),
    items: useMemoryItems(),
  }));
  await waitFor(() => expect(result.current.items[0].loaded).toBe(true));
  act(() => result.current.items[1].removed(items[0]!));
  await waitFor(() => expect(result.current.count.total).toBe(2));
  await act(async () => late.resolve(list(3)));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(result.current.count.total).toBe(2);
});

test.each([
  [503, 1],
  [500, 4],
])("after a %i the first page is read %i time(s)", async (status, reads) => {
  rs.mocked(itemsApi.listMemoryItems).mockRejectedValue(
    Object.assign(new Error("no"), { status }),
  );
  const { result } = mount(() => useMemoryItems());
  await waitFor(() => expect(result.current[0].failed).not.toBeNull());
  expect(itemsApi.listMemoryItems).toHaveBeenCalledTimes(reads);
});
