import { afterEach, expect, test, rs } from "@rstest/core";
import { act, cleanup, renderHook } from "@testing-library/react";

import {
  TurnProgressProvider,
  useTurnProgressContext,
} from "@/core/turn-progress/context";
import { useWorkspaceStartingLong } from "@/core/turn-progress/starting-long";
import type { TurnProgress } from "@/core/turn-progress/types";
import { parseTurnProgress } from "@/core/turn-progress/types";

test("a new start retires the old timer and ignores its delayed finish", async () => {
  rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  const view = renderHook(
    () => {
      const { record, byThread } = useTurnProgressContext();
      const value = byThread.chat;
      return { record, value, long: useWorkspaceStartingLong(value ?? null) };
    },
    { wrapper: TurnProgressProvider },
  );
  function send(sequence: number, active: boolean) {
    const progress = parseTurnProgress({
      type: "synth_start",
      run_id: "run",
      sequence,
      active,
    });
    expect(progress).not.toBeNull();
    act(() => view.result.current.record("chat", progress!));
  }
  send(1, true);
  await act(async () => rs.advanceTimersByTimeAsync(25000));
  send(2, true);
  send(1, false);
  await act(async () => rs.advanceTimersByTimeAsync(5000));
  expect(view.result.current.value?.stage).toBe("workspace_starting");
  expect(view.result.current.long).toBe(false);
  send(2, true);
  await act(async () => rs.advanceTimersByTimeAsync(25000));
  expect(view.result.current.long).toBe(true);
  send(2, false);
  send(2, true);
  expect(view.result.current.value?.stage).toBe("thinking");
  expect(view.result.current.long).toBe(false);
});

afterEach(() => {
  cleanup();
  rs.useRealTimers();
});
test("long startup is based on receipt time and retires on the next run", async () => {
  rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  const progress: TurnProgress = {
    runId: "run",
    stage: "workspace_starting",
    atMs: 900_000,
    receivedAt: Date.now() - 5_000,
  };
  const view = renderHook(
    ({ progress }: { progress: TurnProgress | null }) =>
      useWorkspaceStartingLong(progress),
    { initialProps: { progress } },
  );
  expect(view.result.current).toBe(false);
  await act(async () => rs.advanceTimersByTimeAsync(24_999));
  expect(view.result.current).toBe(false);
  await act(async () => rs.advanceTimersByTimeAsync(1));
  expect(view.result.current).toBe(true);
  view.rerender({
    progress: { ...progress, runId: "next", receivedAt: Date.now() },
  });
  expect(view.result.current).toBe(false);
  view.unmount();
  await act(async () => rs.advanceTimersByTimeAsync(30_000));
});
