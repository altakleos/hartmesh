import { expect, test } from "@rstest/core";

import { isLostRead, lostReadRetry } from "@/core/api/lost-read";

const answered = (status: number) =>
  Object.assign(new Error("answer"), { status });

test.each([
  new TypeError("Failed to fetch"),
  answered(502),
  answered(503),
  answered(504),
])("a read lost on the way is tried again: %s", (error) => {
  expect(isLostRead(error)).toBe(true);
  expect([0, 1, 2, 3].map((n) => lostReadRetry.retry(n, error))).toEqual([
    true,
    true,
    true,
    false,
  ]);
});

test.each([
  ...[400, 401, 403, 404, 409, 429, 500, 507].map(answered),
  new DOMException("slow", "TimeoutError"),
  new DOMException("stopped", "AbortError"),
  new Error("other"),
  null,
])("an answer, or a read given up, is not repeated: %s", (error) => {
  expect(isLostRead(error)).toBe(false);
  expect(lostReadRetry.retry(0, error)).toBe(false);
});

test("the pauses are short", () => {
  expect([0, 1, 2].map(lostReadRetry.retryDelay)).toEqual([500, 1000, 2000]);
});
