import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { cleanup, renderHook } from "@testing-library/react";

/**
 * The prewarm hook asks exactly once per new thread id -- a re-render, a
 * second page on the same thread, and an existing thread all ask nothing.
 */
const api = rs.hoisted(() => ({
  prewarmThreadSandbox: rs.fn(async () => undefined),
}));

rs.mock("@/core/threads/api", () => ({
  prewarmThreadSandbox: api.prewarmThreadSandbox,
}));

import { usePrewarmSandbox } from "@/components/workspace/chats/use-prewarm-sandbox";

beforeEach(() => {
  api.prewarmThreadSandbox.mockClear();
});

afterEach(() => {
  cleanup();
});

test("asks once for a new thread, and not again on re-render", () => {
  const { rerender } = renderHook(
    ({ threadId, enabled }) => usePrewarmSandbox({ threadId, enabled }),
    { initialProps: { threadId: "thread-a", enabled: true } },
  );

  rerender({ threadId: "thread-a", enabled: true });
  rerender({ threadId: "thread-a", enabled: true });

  expect(api.prewarmThreadSandbox).toHaveBeenCalledTimes(1);
  expect(api.prewarmThreadSandbox).toHaveBeenCalledWith("thread-a");
});

test("asks again when the new thread id changes", () => {
  const { rerender } = renderHook(
    ({ threadId, enabled }) => usePrewarmSandbox({ threadId, enabled }),
    { initialProps: { threadId: "thread-a", enabled: true } },
  );

  rerender({ threadId: "thread-b", enabled: true });

  expect(api.prewarmThreadSandbox.mock.calls).toEqual([
    ["thread-a"],
    ["thread-b"],
  ]);
});

test("asks nothing for an existing thread or a mock page", () => {
  renderHook(() =>
    usePrewarmSandbox({ threadId: "thread-old", enabled: false }),
  );
  renderHook(() => usePrewarmSandbox({ threadId: undefined, enabled: true }));

  expect(api.prewarmThreadSandbox).not.toHaveBeenCalled();
});

test("asks once a thread becomes new, not before", () => {
  const { rerender } = renderHook(
    ({ threadId, enabled }) => usePrewarmSandbox({ threadId, enabled }),
    { initialProps: { threadId: "thread-a", enabled: false } },
  );
  expect(api.prewarmThreadSandbox).not.toHaveBeenCalled();

  rerender({ threadId: "thread-a", enabled: true });

  expect(api.prewarmThreadSandbox).toHaveBeenCalledTimes(1);
});
