import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, fireEvent, render } from "@testing-library/react";

import { ScheduledTaskScheduleInput } from "@/components/workspace/scheduled-task-schedule-input";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

afterEach(cleanup);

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
