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

test.each([
  ["daily", "2027-03-13T18:00:00Z", "2027-03-14T08:00:00.000Z"],
  ["hourly", "2027-11-07T06:30:00Z", "2027-11-07T07:00:00.000Z"],
  ["hourly", "2027-11-07T07:30:00Z", "2027-11-07T08:00:00.000Z"],
] as const)(
  "the first %s occurrence follows the clock change after %s",
  (preset, now, expected) => {
    expect(
      nextOccurrence(
        preset,
        { hour: 2, minute: preset === "daily" ? 30 : 0 },
        "America/Chicago",
        new Date(now),
      ),
    ).toBe(expected);
  },
);

test.each([
  ["America/Chicago", "2027-03-14T07:50:00Z", 30, "2027-03-14T08:30:00.000Z"],
  ["Pacific/Chatham", "2027-04-03T13:15:00Z", 45, "2027-04-03T14:00:00.000Z"],
  ["Antarctica/Troll", "2027-10-30T23:20:00Z", 0, "2027-10-31T00:00:00.000Z"],
] as const)(
  "hourly minute stays on the task's clock in %s",
  (zone, start, minute, expected) => {
    expect(nextOccurrence("hourly", { minute }, zone, new Date(start))).toBe(
      expected,
    );
  },
);
