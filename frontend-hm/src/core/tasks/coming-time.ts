import { useCallback, useSyncExternalStore } from "react";

/** The server starts a task that is due within moments; "due now" says a minute. */
export const DUE_GRACE_MS = 60_000;
const TICK_MS = 5_000;

/** The server's next time of a task while it can still be said to come. */
export function comingTime(at: string | null | undefined, now: number) {
  return at && !(Date.parse(at) + DUE_GRACE_MS <= now) ? at : null;
}

function everyTick(tick: () => void) {
  const timer = setInterval(tick, TICK_MS);
  return () => clearInterval(timer);
}
const clock = () => Math.floor(Date.now() / TICK_MS) * TICK_MS;

/** `comingTime` by the page's clock, which moves while nothing else changes. */
export function useComingTime() {
  const now = useSyncExternalStore(everyTick, clock, () => 0);
  return useCallback(
    (at: string | null | undefined) => comingTime(at, now),
    [now],
  );
}
