import { parseCron, WEEKDAYS, type Weekday } from "./cron";
import { scheduledTaskErrorReason } from "./presentation";
import type { ScheduledTask, ScheduledTaskRun } from "./types";

// The list and history refresh independently. Some scheduling failures never
// produce a history row, and a manual trial never replaces the scheduled mark.
export function taskResults(task: ScheduledTask, history: ScheduledTaskRun[]) {
  const scheduled = task.latest_scheduled_run;
  const scheduledAt = scheduled?.finished_at;
  const latest = history.find(
    (row) =>
      row.status === "failed" ||
      row.status === "interrupted" ||
      row.status === "success" ||
      row.status === "unmet",
  );
  const matching =
    scheduledAt &&
    history.find(
      (row) =>
        row.trigger === "scheduled" &&
        row.status === scheduled?.status &&
        row.finished_at &&
        Date.parse(row.finished_at) === Date.parse(scheduledAt),
    );
  const failureTime =
    scheduled && scheduled.status !== "success"
      ? matching
        ? (matching.started_at ?? matching.scheduled_for)
        : scheduledAt
      : null;
  const started = task.last_run_at;
  const failureThreadId = matching ? matching.thread_id : null;
  const finishedAt =
    latest?.finished_at ?? latest?.started_at ?? latest?.scheduled_for;
  if (
    latest &&
    finishedAt &&
    (!started || Date.parse(finishedAt) >= Date.parse(started)) &&
    (!scheduledAt || Date.parse(finishedAt) >= Date.parse(scheduledAt))
  ) {
    return {
      failureTime,
      failureThreadId,
      latest: {
        status: latest.status,
        trigger: latest.trigger,
        error: latest.error,
        threadId: latest.thread_id,
        time: latest.started_at ?? latest.scheduled_for,
      },
    };
  }
  // Do not attach the scheduled verdict to a more recent manual start.
  if (
    !scheduled ||
    !scheduledAt ||
    (started && Date.parse(started) > Date.parse(scheduledAt))
  ) {
    return { failureTime, failureThreadId, latest: null };
  }
  return {
    failureTime,
    failureThreadId,
    latest: {
      status: scheduled.status,
      trigger: "scheduled",
      error: scheduled.error,
      threadId: matching ? matching.thread_id : task.last_thread_id,
      // A failed queue entry may never have launched. last_run_at can
      // still be the time of an earlier successful attempt.
      time:
        scheduled.status === "success" ? (started ?? scheduledAt) : scheduledAt,
    },
  };
}

// Derive the status and recovery action from the same occurrence. Task and
// history reads can finish in either order.
export function taskOverview(task: ScheduledTask, history: ScheduledTaskRun[]) {
  const { latest, failureTime, failureThreadId } = taskResults(task, history);
  const initialState = taskState(task);
  const failed =
    latest?.status === "failed" ||
    latest?.status === "interrupted" ||
    (latest?.status === "unmet" && latest.error === "model_stream_interrupted");
  const recovered =
    Boolean(failureTime) &&
    latest?.trigger === "manual" &&
    latest.status === "success";
  const state =
    initialState === "repeatFailure" && latest && !failed && !recovered
      ? "next"
      : initialState;
  // Unmet Goals store their reason on the task and are omitted from the
  // scheduled summary. A later history result can supersede that reason.
  const scheduledFailure =
    state === "repeatFailure" &&
    (recovered || !isInterruptedReply(task.last_error));
  const failure = failed
    ? latest
    : scheduledFailure
      ? {
          error: task.latest_scheduled_run?.error ?? null,
          threadId: failureThreadId,
          time: failureTime,
        }
      : {
          error: task.last_error,
          threadId: task.last_thread_id,
          time: task.last_run_at,
        };
  const { error } = failure;
  // A manual trial may arrive before the list stops showing Done. Keep its
  // date, explanation and conversation together, even on a finished schedule.
  const review =
    state !== "waiting" &&
    state !== "running" &&
    (failed || !latest || scheduledFailure) &&
    isInterruptedReply(error)
      ? failure
      : null;
  return {
    state,
    latest,
    failed,
    recovered,
    error,
    failureTime,
    review,
  } as const;
}

function isInterruptedReply(error: string | null) {
  return (
    error && scheduledTaskErrorReason(error) === "model_stream_interrupted"
  );
}

export function taskState(task: ScheduledTask) {
  if (task.active_run_status === "queued") return "waiting";
  if (task.status === "running" || task.active_run_status) return "running";
  switch (task.status) {
    case "enabled":
      if (isInterruptedReply(task.last_error)) return "repeatFailure";
      return task.schedule_type !== "once" &&
        (task.latest_scheduled_run?.status === "failed" ||
          task.latest_scheduled_run?.status === "interrupted")
        ? "repeatFailure"
        : "next";
    case "paused":
      if (task.last_error?.startsWith("stopped by the agent in run ")) {
        return "stoppedItself";
      }
      if (task.last_error === "paused after 3 unmet scheduled goal runs") {
        return "goalPause";
      }
      if (task.last_error?.startsWith("schedule can no longer be computed")) {
        return "schedulePause";
      }
      return "paused";
    case "completed":
      return task.schedule_type === "once" ? "done" : "finished";
    case "failed":
      return "failedOnce";
    case "cancelled":
      return "didNotRun";
  }
}

export function taskGroups(tasks: ScheduledTask[]) {
  const result = {
    active: [] as ScheduledTask[],
    paused: [] as ScheduledTask[],
    finished: [] as ScheduledTask[],
  };
  for (const task of tasks) {
    const state = taskState(task);
    if (
      state === "waiting" ||
      state === "running" ||
      task.status === "enabled"
    ) {
      result.active.push(task);
    } else if (task.status === "paused") result.paused.push(task);
    else result.finished.push(task);
  }
  const failing = (task: ScheduledTask) => taskState(task) === "repeatFailure";
  const autoPaused = (task: ScheduledTask) =>
    taskState(task) === "goalPause" || taskState(task) === "schedulePause";
  result.active.sort(
    (first, second) =>
      Number(failing(second)) - Number(failing(first)) ||
      (first.next_run_at ?? "\uffff").localeCompare(
        second.next_run_at ?? "\uffff",
      ),
  );
  result.paused.sort(
    (first, second) => Number(autoPaused(second)) - Number(autoPaused(first)),
  );
  result.finished.sort(
    (first, second) =>
      Date.parse(second.last_run_at ?? second.updated_at) -
      Date.parse(first.last_run_at ?? first.updated_at),
  );
  return result;
}

function calendarDay(time: Date, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone,
    year: "numeric",
    month: "numeric",
    day: "numeric",
  }).formatToParts(time);
  const number = (name: string) =>
    Number(parts.find(({ type }) => type === name)?.value);
  return Date.UTC(number("year"), number("month") - 1, number("day"));
}

export function scheduleClock(value: string, locale: string, timeZone: string) {
  return new Intl.DateTimeFormat(locale, {
    hour: "numeric",
    minute: "2-digit",
    timeZone,
  }).format(new Date(value));
}

export function scheduleDay(
  value: string,
  locale: string,
  timeZone: string,
  relative: (difference: -1 | 0 | 1) => string,
  now = new Date(),
) {
  const date = new Date(value);
  const day = calendarDay(date, timeZone);
  const today = calendarDay(now, timeZone);
  const difference = (day - today) / 86_400_000;
  if (difference === -1 || difference === 0 || difference === 1) {
    return relative(difference);
  }
  return new Intl.DateTimeFormat(locale, {
    weekday: "long",
    month: "short",
    day: "numeric",
    timeZone,
    ...(new Date(day).getUTCFullYear() !== new Date(today).getUTCFullYear() && {
      year: "numeric",
    }),
  }).format(date);
}

// Engines expose different generations of the same zone identifier. Keep
// the exact ID the browser supplied for selection and for the saved task.
const cityNames = [
  ["Asia", "Kolkata", "Calcutta"],
  ["Asia", "Kathmandu", "Katmandu"],
  ["Asia", "Ho Chi Minh", "Saigon"],
  ["Asia", "Yangon", "Rangoon"],
  ["Europe", "Kyiv", "Kiev"],
  ["America", "Nuuk", "Godthab"],
  ["America", "Atikokan", "Coral Harbour"],
  ["Africa", "Asmara", "Asmera"],
  ["Atlantic", "Faroe", "Faeroe"],
  ["Pacific", "Kanton", "Enderbury"],
  ["Pacific", "Chuuk", "Truk"],
  ["Pacific", "Pohnpei", "Ponape"],
] as const;

export function zonePlace(timeZone: string) {
  const city = timeZone.split("/").at(-1)?.replaceAll("_", " ") ?? timeZone;
  if (!timeZone.includes("/") || timeZone.startsWith("Etc/")) {
    return {
      name: timeZone.startsWith("Etc/") ? city : timeZone,
      hasCity: false,
    };
  }
  const pair = cityNames.find(
    ([area, current, old]) =>
      timeZone.startsWith(area + "/") && (city === current || city === old),
  );
  return pair
    ? { name: pair[1], alias: pair[2], hasCity: true }
    : { name: city, hasCity: true };
}

const dateForWeekday: Record<Weekday, number> = {
  mon: 4,
  tue: 5,
  wed: 6,
  thu: 7,
  fri: 8,
  sat: 9,
  sun: 10,
};

export function describeTaskSchedule(
  task: Pick<ScheduledTask, "schedule_type" | "schedule_spec">,
  locale: string,
  copy: {
    once: string;
    daily: (time: string) => string;
    weekdays: (time: string) => string;
    weekly: (days: string, time: string) => string;
    monthly: (day: number, time: string) => string;
    hourly: string;
    hourlyPast: (minutes: number) => string;
    custom: (expression: string) => string;
    interval: (duration: string) => string;
  },
  when: (value: string) => string,
  compact = false,
) {
  const spec = task.schedule_spec;
  if (task.schedule_type === "once") {
    return !compact && typeof spec.run_at === "string"
      ? copy.once + ", " + when(spec.run_at)
      : copy.once;
  }
  if (task.schedule_type === "interval") {
    const seconds = Number(spec.every_seconds);
    const unit =
      seconds % 3600 === 0 ? "hour" : seconds % 60 === 0 ? "minute" : "second";
    return copy.interval(
      new Intl.NumberFormat(locale, {
        style: "unit",
        unit,
        unitDisplay: "long",
      }).format(
        seconds / (unit === "hour" ? 3600 : unit === "minute" ? 60 : 1),
      ),
    );
  }
  const { preset, parts } = parseCron(
    typeof spec.cron === "string" ? spec.cron : "",
  );
  const { hour = 0, minute = 0 } = parts;
  const at = scheduleClock(
    new Date(Date.UTC(2021, 0, 4, hour, minute)).toISOString(),
    locale,
    "UTC",
  );
  switch (preset) {
    case "daily":
      return copy.daily(at);
    case "hourly":
      return minute ? copy.hourlyPast(minute) : copy.hourly;
    case "monthly":
      return copy.monthly(parts.dayOfMonth ?? 1, at);
    case "weekly": {
      const days = parts.weekdays ?? [];
      if (days.length === 7) return copy.daily(at);
      if (
        days.length === 5 &&
        WEEKDAYS.slice(0, 5).every((day) => days.includes(day))
      )
        return copy.weekdays(at);
      const dayFormatter = new Intl.DateTimeFormat(locale, {
        weekday: "long",
        timeZone: "UTC",
      });
      const names = days.map((day) =>
        dayFormatter.format(Date.UTC(2021, 0, dateForWeekday[day])),
      );
      const list =
        locale.startsWith("en") && names.length > 2
          ? names.slice(0, -1).join(", ") + " and " + names.at(-1)
          : new Intl.ListFormat(locale).format(names);
      return copy.weekly(list, at);
    }
    case "custom":
      return copy.custom(parts.raw ?? "");
  }
}
