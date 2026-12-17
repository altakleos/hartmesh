import {
  cronInstants,
  utcToZonedLocalInput,
  WEEKDAYS,
  type CronParts,
  type CronPreset,
} from "./cron";

// Step through calendar dates on the task's clock, not 24-hour UTC intervals.
export function nextOccurrence(
  preset: Exclude<CronPreset, "custom">,
  parts: CronParts,
  zone: string,
  now = new Date(),
) {
  const wall = utcToZonedLocalInput(now.toISOString(), zone);
  const day = new Date(wall.slice(0, 10) + "T00:00:00Z");
  const minute = parts.minute ?? 0;
  for (let i = 0; i < 65; i++, day.setUTCDate(day.getUTCDate() + 1)) {
    if (
      preset === "weekly" &&
      !parts.weekdays?.includes(WEEKDAYS[(day.getUTCDay() + 6) % 7]!)
    )
      continue;
    if (preset === "monthly" && day.getUTCDate() !== parts.dayOfMonth) continue;
    const hourly = preset === "hourly";
    const firstHour = hourly
      ? i === 0
        ? Number(wall.slice(11, 13))
        : 0
      : (parts.hour ?? 8);
    for (let h = firstHour; h < (hourly ? 24 : firstHour + 1); h++) {
      const local = day.getTime() + (h * 60 + minute) * 60_000;
      const next = cronInstants(local, zone, hourly).find(
        (t) => t > now.getTime(),
      );
      if (next !== undefined) return new Date(next).toISOString();
    }
  }
  return null;
}
