import { expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";

import { connectChannelProvider } from "@/core/channels/api";
import { useConnectChannelProvider } from "@/core/channels/hooks";
import type { ChannelConnectResponse } from "@/core/channels/types";

rs.mock("@/core/channels/api", () => ({ connectChannelProvider: rs.fn() }));

test("a retired account cannot publish a late code or start watching its receipt", async () => {
  const client = new QueryClient();
  const { result, unmount } = renderHook(() => useConnectChannelProvider(), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  let finish!: (response: ChannelConnectResponse) => void;
  const post = rs.mocked(connectChannelProvider);
  post.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  const completed = rs.fn();
  let pending!: Promise<ChannelConnectResponse>;
  act(() => {
    pending = result.current.connect("slack", completed, rs.fn());
  });
  const signal = post.mock.calls[0]![1]!.signal!;
  unmount();
  expect(signal.aborted).toBe(true);
  finish({
    provider: "slack",
    code: "late-code",
    attempt_id: "old",
    mode: "binding_code",
    instruction: "late",
    expires_in: 300,
  });
  await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  expect(completed).not.toHaveBeenCalled();
  expect(client.getMutationCache().getAll()).toHaveLength(0);
  client.clear();
});
