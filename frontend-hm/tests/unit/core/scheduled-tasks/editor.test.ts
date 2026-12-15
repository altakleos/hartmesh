import { expect, test } from "@rstest/core";

import { nextOccurrence } from "@/core/scheduled-tasks/editor";
test.each([
  ["daily", "2026-12-06T14:00:00.000Z"],
  ["weekly", "2026-12-07T14:00:00.000Z"],
  ["monthly", "2026-12-31T14:00:00.000Z"],
  ["hourly", "2026-12-05T19:00:00.000Z"],
] as const)(
  "the first %s occurrence uses the chosen clock",
  (preset, expected) => {
    expect(
      nextOccurrence(
        preset,
        { hour: 8, minute: 0, weekdays: ["mon"], dayOfMonth: 31 },
        "America/Chicago",
        new Date("2026-12-05T18:30:00Z"),
      ),
    ).toBe(expected);
  },
);
test("a missing day in a shorter month is skipped", () => {
  expect(
    nextOccurrence(
      "monthly",
      { hour: 9, minute: 5, dayOfMonth: 31 },
      "UTC",
      new Date("2026-04-01T00:00:00Z"),
    ),
  ).toBe("2026-05-31T09:05:00.000Z");
});
