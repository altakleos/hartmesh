import { expect, rs, test } from "@rstest/core";
import { fireEvent, render } from "@testing-library/react";

import { ScheduledTaskScheduleInput } from "@/components/workspace/scheduled-task-schedule-input";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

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
    const input = view.container.querySelector<HTMLInputElement>(
      "input[type=datetime-local]",
    )!;
    expect(input.value).toBe(display);
    expect(onChange).toHaveBeenLastCalledWith(initial);
    fireEvent.change(input, { target: { value: edited } });
    expect(onChange).toHaveBeenLastCalledWith({
      ...initial,
      schedule_spec: { run_at: next },
    });
  },
);
