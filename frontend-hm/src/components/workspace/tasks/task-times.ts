import type { ScheduledTaskOverviewCopy } from "@/core/i18n/locales/scheduled-task-overview";
import {
  scheduleClock,
  scheduleDay,
  zonePlace,
} from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";

/** Days and times of a task in its own zone, which is named where the reader is in another one. */
export function taskTimeFormat(
  task: Pick<ScheduledTask, "timezone">,
  locale: string,
  copy: ScheduledTaskOverviewCopy,
) {
  const deviceZone = new Intl.DateTimeFormat().resolvedOptions().timeZone;
  let zone = task.timezone || "UTC";
  let canonical = zone;
  try {
    canonical = new Intl.DateTimeFormat(locale, {
      timeZone: zone,
    }).resolvedOptions().timeZone;
  } catch {
    zone = canonical = "UTC";
  }
  const city = zonePlace(zone);
  const place = city.hasCity ? copy.zone(city.name) : city.name;
  const elsewhere = canonical !== deviceZone;
  const relative = (difference: -1 | 0 | 1) =>
    [copy.yesterday, copy.today, copy.tomorrow][difference + 1]!;
  const day = (value: string) => scheduleDay(value, locale, zone, relative);
  const localClock = (value: string) => scheduleClock(value, locale, zone);
  const withZone = (value: string) =>
    elsewhere ? copy.besideZone(value, place) : value;
  const clock = (value: string) => withZone(localClock(value));
  const when = (value: string) =>
    withZone(copy.dayAndTime(day(value), localClock(value)));
  return { day, clock, when, place, elsewhere };
}
