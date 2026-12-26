"use client";
import { TriangleAlertIcon } from "lucide-react";
import { useState, useEffect, useLayoutEffect, useRef, useMemo } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { GatewayApiError } from "@/core/api/errors";
import { useI18n } from "@/core/i18n/hooks";
import { scheduledTaskOverviewTranslations } from "@/core/i18n/locales/scheduled-task-overview";
import { previewSchedule } from "@/core/scheduled-tasks/api";
import {
  pad2,
  parseCron,
  serializeCron,
  normalizeScheduleOffset,
  utcToZonedLocalInput,
  WEEKDAYS,
  zonedLocalToUtcIso,
  type CronPreset,
  type Weekday,
} from "@/core/scheduled-tasks/cron";
import { nextOccurrence } from "@/core/scheduled-tasks/editor";
import {
  describeTaskSchedule,
  scheduleDay,
  scheduleClock,
  zonePlace,
} from "@/core/scheduled-tasks/task-overview";
import type { ScheduledTask } from "@/core/scheduled-tasks/types";
import { allowedPreset } from "@/core/synth-tasks/form";

import { TaskPicker } from "./scheduled-task-picker";
export type ScheduleValue = Pick<
  ScheduledTask,
  "schedule_type" | "schedule_spec" | "timezone"
>;
const FALLBACK_TIMEZONES = [
  "UTC",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Asia/Singapore",
  "Europe/London",
  "Europe/Berlin",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
];

function detectBrowserTimezone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (typeof tz === "string" && tz.length > 0) {
      return tz;
    }
  } catch {
    // resolvedOptions unavailable
  }
  return "UTC";
}

function timezoneOptions(): string[] {
  const supported = (
    Intl as unknown as {
      supportedValuesOf?: (key: string) => string[] | undefined;
    }
  ).supportedValuesOf?.("timeZone");
  if (Array.isArray(supported) && supported.length > 0) {
    return supported;
  }
  return FALLBACK_TIMEZONES;
}

const TIMEZONE_OPTIONS = timezoneOptions();

const presets: CronPreset[] = [
  "daily",
  "weekly",
  "monthly",
  "hourly",
  "custom",
];
function usePreview(expression: string, zone: string) {
  const key = expression + " " + zone;
  const [result, setResult] = useState<{
    key: string;
    times?: string[];
    invalid?: boolean;
  }>();
  useEffect(() => {
    if (!expression || !zone) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void previewSchedule(expression, zone, controller.signal).then(
        (times) => {
          if (!controller.signal.aborted) setResult({ key, times });
        },
        (error: unknown) => {
          if (!controller.signal.aborted)
            setResult({
              key,
              invalid:
                error instanceof GatewayApiError &&
                error.code === "invalid_schedule",
            });
        },
      );
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key, expression, zone]);
  return result?.key === key ? result : undefined;
}

export function ScheduledTaskScheduleInput({
  initial,
  onChange,
  submitted = false,
  onDirty,
  onPreviewPending,
  scheduleTypeLocked = false,
  timing,
  dailyAtMost = false,
  box,
}: {
  /** Chosen outside, so that this asks for the times only. */
  timing?: "once" | "repeats";
  dailyAtMost?: boolean;
  /** Says in the caller's words when it runs. */
  box?: (run: {
    once: boolean;
    schedule: string;
    zone: string;
    /** When it runs once, or first. */
    first?: string;
    /** What the server said of a custom schedule. */
    next?: string;
  }) => React.ReactNode;
  initial: ScheduleValue;
  onChange: (value: ScheduleValue) => void;
  submitted?: boolean;
  onPreviewPending?: (pending: boolean) => void;
  onDirty?: () => void;
  scheduleTypeLocked?: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = t.scheduledTasks.editor;
  const overview = scheduledTaskOverviewTranslations(locale);
  const [device, setDevice] = useState("");
  const [zone, setZone] = useState(initial.timezone);
  const zoneButton = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const local = detectBrowserTimezone();
    setDevice(local);
    setZone((z) => z || local);
  }, []);
  const validZone = useMemo(() => {
    try {
      return (
        !!zone && Boolean(new Intl.DateTimeFormat(locale, { timeZone: zone }))
      );
    } catch {
      return false;
    }
  }, [zone, locale]);
  const [chosenOnce, setOnce] = useState(initial.schedule_type === "once");
  const once = timing ? timing === "once" : chosenOnce;
  const initialCron =
    typeof initial.schedule_spec.cron === "string"
      ? initial.schedule_spec.cron
      : "";
  const [parsed] = useState(() => parseCron(initialCron));
  const [chosenPreset, setPreset] = useState<CronPreset | "interval">(
    initial.schedule_type === "interval"
      ? "interval"
      : initial.schedule_type === "once"
        ? "daily"
        : parsed.preset,
  );
  const preset = allowedPreset(chosenPreset, dailyAtMost);
  const [days, setDays] = useState<Weekday[] | undefined>(
    parsed.parts.weekdays,
  );
  const [month, setMonth] = useState(parsed.parts.dayOfMonth ?? 1);
  const [minute, setMinute] = useState(parsed.parts.minute ?? 0);
  const [raw, setRaw] = useState(initialCron);
  const stored =
    typeof initial.schedule_spec.run_at === "string"
      ? initial.schedule_spec.run_at
      : "";
  // Keep the precise instant, including the later occurrence of an ambiguous local time.
  const original = useRef(
    stored && /[T ].*(?:Z|[+-]\d{2}(?::?\d{2})?)$/i.test(stored)
      ? normalizeScheduleOffset(stored)
      : "",
  );
  const wall = validZone && stored ? utcToZonedLocalInput(stored, zone) : "";
  const [date, setDate] = useState(wall.slice(0, 10));
  const [onceTime, setOnceTime] = useState(
    wall.slice(11).replace(/(\.\d{3})\d+$/, "$1") || "08:00",
  );
  const [clock, setClock] = useState(
    pad2(parsed.parts.hour ?? 8) + ":" + pad2(parsed.parts.minute ?? 0),
  );
  const [hour, min] = clock.split(":").map(Number);
  const parts = {
    hour,
    minute: preset === "hourly" ? minute : min,
    weekdays: days,
    dayOfMonth: month,
  };
  const expression =
    once || preset === "interval"
      ? ""
      : preset === "custom"
        ? raw.trim()
        : (preset !== "hourly" && !clock) ||
            (preset === "weekly" && !days?.length)
          ? ""
          : serializeCron(preset, parts);
  const preview = usePreview(preset === "custom" ? expression : "", zone);
  const pending = !!(preset === "custom" && expression && zone && !preview);
  useLayoutEffect(() => {
    onPreviewPending?.(pending);
  }, [pending, onPreviewPending]);
  const instant =
    once && validZone && date && onceTime
      ? original.current || zonedLocalToUtcIso(date + "T" + onceTime, zone)
      : "";
  // A time that has passed runs no more, also one that passes while it stands here.
  const [checked, check] = useState(0);
  const passed = !!instant && Date.parse(instant) <= Date.now();
  useEffect(() => {
    const wait = Date.parse(instant) - Date.now();
    if (!(wait > 0)) return;
    const again = () => check((n) => n + 1);
    // A computer that slept is late with its timers.
    document.addEventListener("visibilitychange", again);
    // Longer than a timer can wait is weeks away; it would fire at once.
    const timer = wait <= 2 ** 31 - 1 ? setTimeout(again, wait) : undefined;
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", again);
    };
  }, [instant, checked]);
  const interval = !once && preset === "interval";
  const value = useMemo<ScheduleValue>(
    () => ({
      schedule_type: once ? "once" : interval ? "interval" : "cron",
      schedule_spec: once
        ? instant
          ? { run_at: instant }
          : {}
        : interval
          ? initial.schedule_spec
          : expression
            ? { cron: expression }
            : {},
      timezone: zone,
    }),
    [once, interval, initial.schedule_spec, instant, expression, zone],
  );
  useEffect(() => {
    if (zone) onChange(value);
  }, [zone, onChange, value]);
  const when = (v: string) =>
    overview.dayAndTime(
      scheduleDay(
        v,
        locale,
        zone,
        (d) => [overview.yesterday, overview.today, overview.tomorrow][d + 1]!,
      ),
      scheduleClock(v, locale, zone),
    );
  const place = zonePlace(zone);
  const zoneLabel = place.hasCity ? overview.zone(place.name) : place.name;
  const name = validZone
    ? describeTaskSchedule(value, locale, overview.schedule, when)
    : "";
  const first =
    !once &&
    validZone &&
    preset !== "custom" &&
    preset !== "interval" &&
    expression
      ? nextOccurrence(preset, parts, zone)
      : null;
  const next =
    preset === "custom" && !once && preview
      ? preview.times
        ? copy.next(preview.times.map(when).join("; "))
        : copy.noPreview
      : undefined;
  const dateError =
    once &&
    submitted &&
    (!date
      ? copy.needDate
      : !onceTime
        ? ""
        : !instant || Date.parse(instant) <= Date.now()
          ? copy.past
          : Date.parse(instant) < Date.now() + 60000
            ? copy.soon
            : "");
  const cronError =
    preset === "custom" &&
    !once &&
    (preview?.invalid
      ? copy.badCron(t.pages.appName)
      : submitted && !expression
        ? copy.needCron
        : "");
  const timeError = (once ? submitted && !onceTime : !clock)
    ? copy.needTime
    : "";
  const missingDays = submitted && !days?.length;
  const selectClass =
    "control-target bg-background border-control w-full min-w-0 rounded-lg border px-3 text-base" +
    (timing ? " bg-surface! border-(--control) font-normal" : "");
  const showClock = once || ["daily", "weekly", "monthly"].includes(preset);
  const weekday = (index: number, style: "long" | "short") =>
    new Intl.DateTimeFormat(locale, { weekday: style, timeZone: "UTC" }).format(
      new Date(Date.UTC(2021, 0, 4 + index)),
    );
  function changePreset(next: CronPreset) {
    setPreset(next);
    if (next === "weekly" && !days)
      setDays([WEEKDAYS[(new Date().getDay() + 6) % 7]!]);
    if (
      next === "custom" &&
      parsed.preset !== "custom" &&
      (!timing || raw === initialCron)
    )
      setRaw("");
  }
  const daySuffix = (n: number) =>
    locale === "zh-CN"
      ? n + "日"
      : n +
        ([11, 12, 13].includes(n)
          ? "th"
          : (({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[
              n % 10
            ] ?? "th"));
  return (
    <section
      className="grid min-w-0 gap-3"
      data-testid="schedule-input"
      onChange={(event) => {
        if (event.currentTarget.contains(event.target)) onDirty?.();
      }}
    >
      {!scheduleTypeLocked && !timing && (
        <fieldset className="min-w-0">
          <legend className="mb-2 font-semibold">{copy.when}</legend>
          <div className="bg-muted grid grid-cols-2 rounded-lg p-1">
            {[false, true].map((single) => (
              <label
                key={String(single)}
                className="control-target has-focus-visible:outline-primary has-checked:bg-background flex items-center justify-center rounded-md has-checked:font-semibold has-checked:shadow-sm has-focus-visible:outline-2"
              >
                <input
                  className="sr-only"
                  type="radio"
                  name="timing"
                  checked={once === single}
                  onChange={() => setOnce(single)}
                />
                {single ? copy.once : copy.repeat}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {!once && (
        <label className="grid min-w-0 gap-1 text-sm font-semibold">
          {copy.frequency}
          <select
            data-theme-part="field"
            data-testid="schedule-preset"
            value={preset}
            className={selectClass}
            onChange={(e) => changePreset(e.target.value as CronPreset)}
          >
            {interval && <option value="interval">{name}</option>}
            {presets
              .filter((p) => allowedPreset(p, dailyAtMost) === p)
              .map((p) => (
                <option key={p} value={p}>
                  {copy[p]}
                </option>
              ))}
          </select>
        </label>
      )}
      {!once && preset === "weekly" && (
        <fieldset className="min-w-0">
          <legend className="mb-1 text-sm font-semibold">{copy.on}</legend>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(2.25rem,1fr))] gap-1">
            {WEEKDAYS.map((d, i) => (
              <button
                type="button"
                key={d}
                data-theme-part="plain"
                className="control-target aria-pressed:bg-accent aria-pressed:border-primary min-w-0! rounded-lg border text-sm before:w-full!"
                aria-label={weekday(i, "long")}
                aria-pressed={days?.includes(d) ?? false}
                data-invalid={missingDays || undefined}
                aria-describedby={missingDays ? "week-error" : undefined}
                onClick={() => {
                  onDirty?.();
                  setDays((ds) =>
                    ds?.includes(d)
                      ? ds.filter((item) => item !== d)
                      : [...(ds ?? []), d],
                  );
                }}
              >
                {weekday(i, "short")}
              </button>
            ))}
          </div>
          {missingDays && (
            <p id="week-error" className="text-bad mt-1.5 text-sm">
              <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
              {copy.needDays}
            </p>
          )}
        </fieldset>
      )}
      <div
        className={
          !once && preset === "monthly"
            ? "grid grid-cols-2 items-start gap-2"
            : "contents"
        }
      >
        {!once && preset === "monthly" && (
          <>
            <label className="grid gap-1 text-sm font-semibold">
              {copy.monthDay}
              <select
                data-theme-part="field"
                className={selectClass}
                value={month}
                onChange={(e) => setMonth(Number(e.target.value))}
              >
                {Array.from({ length: 31 }, (_, i) => (
                  <option value={i + 1} key={i}>
                    {daySuffix(i + 1)}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        {!once && preset === "hourly" && (
          <label className="grid gap-1 text-sm font-semibold">
            {copy.minutes}
            <select
              data-theme-part="field"
              className={selectClass}
              value={minute}
              onChange={(e) => setMinute(Number(e.target.value))}
            >
              {Array.from(
                new Set([
                  ...Array.from({ length: 12 }, (_, i) => i * 5),
                  minute,
                ]),
              )
                .sort((a, b) => a - b)
                .map((n) => (
                  <option key={n} value={n}>
                    {n || copy.zero}
                  </option>
                ))}
            </select>
          </label>
        )}
        {showClock && (
          <div className={once ? "grid grid-cols-2 gap-2" : ""}>
            {once && (
              <div className="min-w-0">
                <label htmlFor="task-day" className="text-sm font-semibold">
                  {copy.day}
                </label>
                <Input
                  id="task-day"
                  type="date"
                  value={date}
                  aria-invalid={!!dateError}
                  aria-describedby={dateError ? "day-error" : undefined}
                  onChange={(e) => {
                    original.current = "";
                    setDate(e.target.value);
                  }}
                />
                {dateError && (
                  <p id="day-error" className="text-bad mt-1.5 text-sm">
                    <TriangleAlertIcon
                      aria-hidden
                      className="mr-1 inline size-4"
                    />
                    {dateError}
                  </p>
                )}
              </div>
            )}
            <div className="min-w-0">
              <label htmlFor="task-time" className="text-sm font-semibold">
                {copy.time}
              </label>
              <Input
                id="task-time"
                type="time"
                value={once ? onceTime : clock}
                step={once && onceTime.length > 5 ? "0.001" : 60}
                aria-invalid={!!timeError}
                aria-describedby={timeError ? "time-error" : undefined}
                onChange={(e) => {
                  if (once) {
                    original.current = "";
                    setOnceTime(e.target.value);
                  } else {
                    setClock(e.target.value);
                    // Every day was put in for what a synth cannot do. Now it is chosen.
                    setPreset(preset);
                  }
                }}
              />
              {timeError && (
                <p className="text-bad mt-1.5 text-sm" id="time-error">
                  <TriangleAlertIcon
                    aria-hidden
                    className="mr-1 inline size-4"
                  />
                  {timeError}
                </p>
              )}
            </div>
          </div>
        )}
      </div>
      {!once && preset === "monthly" && month > 28 && (
        <p>{overview.shortestMonth(month)}</p>
      )}
      {!once && preset === "custom" && (
        <div>
          <label htmlFor="expression" className="text-sm font-semibold">
            {copy.cron}
          </label>
          <Input
            id="expression"
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            aria-invalid={!!cronError}
            aria-describedby={cronError ? "cron-error" : "cron-help"}
          />
          {cronError && (
            <p id="cron-error" className="text-bad mt-1.5 text-sm">
              <TriangleAlertIcon aria-hidden className="mr-1 inline size-4" />
              {cronError}
            </p>
          )}
          <p id="cron-help" className="text-muted-foreground mt-1.5 text-sm">
            {copy.cronHelp}
          </p>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-2 text-sm">
        <span className="min-h-5 min-w-1" data-testid="schedule-timezone">
          {validZone ? copy.clock(zoneLabel) : ""}
        </span>
        <Button
          type="button"
          variant="link"
          className={
            timing ? "h-auto shrink px-0 text-left whitespace-normal" : "px-0"
          }
          aria-invalid={!!zone && !validZone}
          ref={zoneButton}
          onClick={() => setOpen(true)}
        >
          {copy.changeZone}
        </Button>
      </div>
      {open && (
        <TaskPicker
          kind="zone"
          returnFocus={zoneButton}
          device={device}
          options={TIMEZONE_OPTIONS}
          selected={zone}
          close={() => setOpen(false)}
          choose={(next) => {
            if (next !== zone) {
              original.current = "";
              setZone(next);
              onDirty?.();
            }
          }}
        />
      )}
      <div
        data-testid="schedule-preview"
        role="status"
        className="bg-accent rounded-lg p-3 text-sm wrap-anywhere empty:hidden"
      >
        {validZone &&
          (once ? instant && !passed : expression || interval) &&
          !cronError &&
          (box ? (
            box({
              once,
              schedule: name.replace(/^./, (c) => c.toLowerCase()),
              zone: zoneLabel,
              first: once ? when(instant) : first ? when(first) : undefined,
              next,
            })
          ) : (
            <>
              {copy.runs(
                name.replace(/^./, (c) => c.toLowerCase()),
                zoneLabel,
              )}
              {first && " " + copy.first(when(first))}
              {next && " " + next}
            </>
          ))}
      </div>
    </section>
  );
}
