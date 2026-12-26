import { afterEach, describe, expect, rs, test } from "@rstest/core";
import { act, cleanup, fireEvent, render } from "@testing-library/react";

import { ScheduledTaskScheduleInput } from "@/components/workspace/scheduled-task-schedule-input";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

rs.mock("@/components/workspace/scheduled-task-picker", () => ({
  TaskPicker: ({ choose }: { choose: (id: string, name: string) => void }) => (
    <button type="button" onClick={() => choose("America/Chicago", "Chicago")}>
      Chicago
    </button>
  ),
}));

afterEach(() => {
  cleanup();
  rs.useRealTimers();
});

test.each([
  [
    "Asia/Shanghai",
    "2026-12-07T01:02:03.123456+00:00",
    "2026-12-07T09:02:03.123",
    "2026-12-07T09:02:04.123",
    "2026-12-07T01:02:04.123+00:00",
  ],
  [
    "America/New_York",
    "2026-11-01T06:30:45.123456+00:00",
    "2026-11-01T01:30:45.123",
    "2026-11-01T01:30:46.123",
    "2026-11-01T05:30:46.123+00:00",
  ],
])(
  "preserves the stored instant and full precision until the %s time is edited",
  (zone, instant, display, edited, next) => {
    const onChange = rs.fn();
    const initial = {
      schedule_type: "once" as const,
      schedule_spec: { run_at: instant },
      timezone: zone,
    };
    const view = render(
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <ScheduledTaskScheduleInput initial={initial} onChange={onChange} />
      </I18nContext.Provider>,
    );
    const input =
      view.container.querySelector<HTMLInputElement>("input[type=time]")!;
    expect(
      view.container.querySelector<HTMLInputElement>("input[type=date]")!
        .value +
        "T" +
        input.value,
    ).toBe(display);
    expect(onChange).toHaveBeenLastCalledWith(initial);
    fireEvent.change(input, { target: { value: edited.slice(11) } });
    expect(onChange).toHaveBeenLastCalledWith({
      ...initial,
      schedule_spec: { run_at: next },
    });
  },
);

test("opening a saved cron without an expression leaves its replacement empty", () => {
  const onChange = rs.fn();
  render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <ScheduledTaskScheduleInput
        initial={{ schedule_type: "cron", schedule_spec: {}, timezone: "UTC" }}
        scheduleTypeLocked
        onChange={onChange}
      />
    </I18nContext.Provider>,
  );
  expect(onChange).toHaveBeenLastCalledWith({
    schedule_type: "cron",
    schedule_spec: {},
    timezone: "UTC",
  });
});

test("a stored unsupported timezone keeps its one-time schedule visible for repair", () => {
  const onChange = rs.fn();
  const view = render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <ScheduledTaskScheduleInput
        initial={{
          schedule_type: "once",
          schedule_spec: { run_at: "2026-12-07T01:02:03Z" },
          timezone: "Removed/Zone",
        }}
        scheduleTypeLocked
        onChange={onChange}
      />
    </I18nContext.Provider>,
  );
  expect(view.container.querySelector("input[type=time]")).toBeTruthy();
  expect(onChange).toHaveBeenLastCalledWith({
    schedule_type: "once",
    schedule_spec: {},
    timezone: "Removed/Zone",
  });
});

for (const [locale, t, frequency, zone] of [
  ["en-US", enUS, "How often", "Change the time zone"],
  ["zh-CN", zhCN, "重复频率", "更改时区"],
] as const) {
  test(`frequency and time zone have accessible names in ${locale}`, () => {
    const view = render(
      <I18nContext.Provider value={{ locale, t, setLocale: () => undefined }}>
        <ScheduledTaskScheduleInput
          initial={{
            schedule_type: "cron",
            schedule_spec: { cron: "0 8 * * *" },
            timezone: "UTC",
          }}
          onChange={rs.fn()}
        />
      </I18nContext.Provider>,
    );
    expect(view.getByRole("combobox", { name: frequency })).toBe(
      view.getByTestId("schedule-preset"),
    );
    expect(view.getByRole("button", { name: zone }).textContent).toBe(zone);
    view.unmount();
  });
}

test.each(["once", "cron"] as const)(
  "a missing %s time cannot be a past time or midnight",
  (schedule_type) => {
    const change = rs.fn();
    const view = render(
      <I18nContext.Provider
        value={{ locale: "en-US", t: enUS, setLocale: () => undefined }}
      >
        <ScheduledTaskScheduleInput
          submitted
          onChange={change}
          initial={{
            schedule_type,
            schedule_spec:
              schedule_type === "once"
                ? { run_at: "2035-03-12T15:00:00Z" }
                : { cron: "0 8 * * *" },
            timezone: "UTC",
          }}
        />
      </I18nContext.Provider>,
    );
    fireEvent.change(view.container.querySelector("input[type=time]")!, {
      target: { value: "" },
    });
    expect(view.getAllByText("Choose the time.")).toHaveLength(1);
    expect(view.queryByText(/That time has passed/)).toBeNull();
    expect(view.getByTestId("schedule-preview").textContent).toBe("");
    expect(change).toHaveBeenLastCalledWith({
      schedule_type,
      schedule_spec: {},
      timezone: "UTC",
    });
  },
);

describe("a time that has passed", () => {
  const NOW = "2026-12-26T15:00:00Z";
  function at(time: string, props: { submitted?: boolean } = {}) {
    rs.useFakeTimers();
    rs.setSystemTime(new Date(NOW));
    const view = render(
      <I18nContext.Provider
        value={{ locale: "en-US", t: enUS, setLocale: () => undefined }}
      >
        <ScheduledTaskScheduleInput
          {...props}
          onChange={rs.fn()}
          initial={{
            schedule_type: "once",
            schedule_spec: { run_at: time },
            timezone: "UTC",
          }}
          box={({ first }) => (
            <>
              <p>Runs {first}.</p>
              <p>The result waits for you.</p>
            </>
          )}
        />
      </I18nContext.Provider>,
    );
    const box = () => view.getByTestId("schedule-preview").textContent;
    const set = (type: "date" | "time", value: string) =>
      fireEvent.change(view.container.querySelector(`input[type=${type}]`)!, {
        target: { value },
      });
    const pass = (ms: number) =>
      act(() => {
        rs.advanceTimersByTime(ms);
      });
    return { view, box, set, pass };
  }

  // A task that already ran is edited: its time is behind.
  test.each(["2026-12-26T15:00:00Z", "2026-01-01T09:00:00Z"])(
    "says nothing of running at %s",
    (time) => {
      const { view, box } = at(time);
      expect(box()).toBe("");
      expect(view.queryByText(/That time has passed/)).toBeNull();
    },
  );

  test("still gives its error with the press, and only that", () => {
    const { view, box } = at("2026-01-01T09:00:00Z", { submitted: true });
    expect(view.getByText(/That time has passed/)).toBeTruthy();
    expect(box()).toBe("");
  });

  test("empties the box while the form stands open", () => {
    const { box, pass } = at("2026-12-26T15:05:00Z");
    expect(box()).toContain("Runs ");
    pass(5 * 60_000 - 1);
    expect(box()).toContain("The result waits for you.");
    pass(1);
    expect(box()).toBe("");
  });

  test("keeps the box in the last minute, which is too soon", () => {
    const { view, box } = at("2026-12-26T15:00:30Z", { submitted: true });
    expect(view.getByText(/less than a minute away/)).toBeTruthy();
    expect(box()).toContain("Runs ");
  });

  test("brings the box back with another day or time", () => {
    const { box, set } = at("2026-01-01T09:00:00Z");
    set("date", "2027-01-01");
    expect(box()).toContain("Runs ");
    set("date", "2026-12-26");
    set("time", "14:00");
    expect(box()).toBe("");
    set("time", "16:00");
    expect(box()).toContain("Runs ");
  });

  test("brings the box back with another time zone", () => {
    const { view, box } = at("2026-01-01T09:00:00Z");
    // 14:00 has passed in UTC, and not yet in Chicago.
    fireEvent.change(view.container.querySelector("input[type=date]")!, {
      target: { value: "2026-12-26" },
    });
    fireEvent.change(view.container.querySelector("input[type=time]")!, {
      target: { value: "14:00" },
    });
    expect(box()).toBe("");
    fireEvent.click(view.getByRole("button", { name: "Change the time zone" }));
    fireEvent.click(view.getByRole("button", { name: "Chicago" }));
    expect(box()).toContain("Runs ");
  });

  // The clock was set back meanwhile, so the timer ends before the time.
  test("waits again when its timer ends before the time", () => {
    const { box, pass } = at("2026-12-26T15:05:00Z");
    rs.setSystemTime(new Date("2026-12-26T14:59:00Z"));
    pass(5 * 60_000);
    expect(box()).toContain("Runs ");
    pass(60_000);
    expect(box()).toBe("");
  });

  // A computer that slept does not count its timers through the night.
  test("looks again when the page comes back into view", () => {
    const { box } = at("2026-12-26T15:05:00Z");
    rs.setSystemTime(new Date("2026-12-26T18:00:00Z"));
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(box()).toBe("");
  });

  test("keeps one timer, for the time that is chosen now", () => {
    const { view, set } = at("2026-12-26T15:05:00Z");
    set("time", "17:00");
    set("time", "18:00");
    expect(rs.getTimerCount()).toBe(1);
    view.unmount();
    expect(rs.getTimerCount()).toBe(0);
  });

  test("starts no timer for a day beyond what a timer can wait", () => {
    at("2035-07-02T09:00:00Z");
    expect(rs.getTimerCount()).toBe(0);
  });
});
