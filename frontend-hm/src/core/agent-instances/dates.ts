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
