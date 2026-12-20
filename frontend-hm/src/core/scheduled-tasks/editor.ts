import {
  cronInstants,
  nextHourly,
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
  const minute = parts.minute ?? 0;
  if (preset === "hourly") return nextHourly(minute, zone, now);
  const wall = utcToZonedLocalInput(now.toISOString(), zone);
  const day = new Date(wall.slice(0, 10) + "T00:00:00Z");
  for (let i = 0; i < 65; i++, day.setUTCDate(day.getUTCDate() + 1)) {
    if (
      preset === "weekly" &&
      !parts.weekdays?.includes(WEEKDAYS[(day.getUTCDay() + 6) % 7]!)
    )
      continue;
    if (preset === "monthly" && day.getUTCDate() !== parts.dayOfMonth) continue;
    const local = day.getTime() + ((parts.hour ?? 8) * 60 + minute) * 60_000;
    const [next] = cronInstants(local, zone);
    if (next !== undefined && next > now.getTime())
      return new Date(next).toISOString();
  }
  return null;
}
