export function displayFileDay(
  at: Date,
  locale: string,
  relative: { today: string; yesterday: string },
) {
  const today = new Date();
  if (at.toDateString() === today.toDateString()) return relative.today;
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (at.toDateString() === yesterday.toDateString()) return relative.yesterday;
  return new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
    ...(at.getFullYear() !== today.getFullYear() ? { year: "numeric" } : {}),
  }).format(at);
}

export function displayFileSize(size: number, locale: string, small: string) {
  if (!Number.isFinite(size) || size < 1000) return small;
  const power = Math.min(3, Math.floor(Math.log10(size) / 3));
  const amount = size / 1000 ** power;
  const text = new Intl.NumberFormat(locale, {
    maximumFractionDigits: power > 1 && amount < 10 ? 1 : 0,
  }).format(amount);
  return `${text} ${["B", "KB", "MB", "GB"][power]}`;
}

export function sharedCopyDate(
  timestamp: string,
  locale: string,
  relative: { today: string; yesterday: string },
) {
  const today = relative.today.toLocaleLowerCase(locale);
  const yesterday = relative.yesterday.toLocaleLowerCase(locale);
  const day = displayFileDay(new Date(timestamp), locale, { today, yesterday });
  const asOf =
    locale === "zh-CN" || day === today || day === yesterday
      ? day
      : `on ${day}`;
  return { day, asOf };
}
