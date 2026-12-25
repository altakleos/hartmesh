function read(value: string | null): Date | null {
  const date = value ? new Date(value) : null;
  return date && Number.isFinite(date.valueOf()) ? date : null;
}

export function dateText(value: string | null, locale: string): string {
  const date = read(value);
  return date
    ? new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(date)
    : "…";
}

export function dateTimeText(value: string | null, locale: string): string {
  const date = read(value);
  return date
    ? new Intl.DateTimeFormat(locale, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date)
    : "…";
}

/** "today", "yesterday" or the date, for the middle of a sentence. `full` adds the weekday. */
export function dayText(value: string, locale: string, full = false): string {
  const date = read(value);
  if (!date) return "…";
  const now = new Date();
  const midnight = (at: Date) =>
    Date.UTC(at.getFullYear(), at.getMonth(), at.getDate());
  const days = (midnight(date) - midnight(now)) / 86_400_000;
  if (days === 0 || days === -1)
    return new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(
      days,
      "day",
    );
  return new Intl.DateTimeFormat(locale, {
    ...(full ? { weekday: "long" } : {}),
    month: "short",
    day: "numeric",
  }).format(date);
}

export function assignmentTime(value: string | null, locale: string): string {
  const date = read(value);
  return date
    ? new Intl.DateTimeFormat(locale, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      }).format(date)
    : "…";
}
