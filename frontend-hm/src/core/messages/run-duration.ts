import type { Message } from "@langchain/langgraph-sdk";

import type { MessageGroup } from "./utils";

export type TurnOutcome = "finished" | "stopped" | "interrupted" | "running";

interface RunTurnResult {
  runId: string;
  durationSeconds?: number;
  outcome?: TurnOutcome;
}

export interface RunDurationFormatter {
  lessThanSecond: string;
  hours: (value: number) => string;
  minutes: (value: number) => string;
  seconds: (value: number) => string;
  separator: string;
}

type MessageWithRunId = Message & { run_id?: unknown };

export function getMessageRunId(message: Message): string | undefined {
  const runId = (message as MessageWithRunId).run_id;
  return typeof runId === "string" && runId.length > 0 ? runId : undefined;
}

function normalizeDuration(value: unknown): number | undefined {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return undefined;
  }
  return Math.floor(value);
}

export function getTurnOutcome(value: unknown): TurnOutcome | undefined {
  if (
    value === "finished" ||
    value === "stopped" ||
    value === "interrupted" ||
    value === "running"
  ) {
    return value;
  }
}

/**
 * Place each run's metadata after its last visible group. Legacy messages may
 * carry only a wall-clock duration and may repeat it across the run.
 */
export function getRunTurnResultsByGroupIndex(
  groups: MessageGroup[],
): RunTurnResult[][] {
  const displays = groups.map(() => [] as RunTurnResult[]);
  const resultsByRunId = new Map<string, RunTurnResult>();
  const lastGroupIndexByRunId = new Map<string, number>();

  groups.forEach((group, groupIndex) => {
    for (const message of group.messages) {
      const runId = getMessageRunId(message);
      if (!runId) {
        continue;
      }

      lastGroupIndexByRunId.set(runId, groupIndex);
      if (message.type !== "ai") {
        continue;
      }

      const duration = normalizeDuration(
        message.additional_kwargs?.turn_duration,
      );
      const outcome = getTurnOutcome(message.additional_kwargs?.turn_outcome);
      if (duration !== undefined || outcome !== undefined) {
        resultsByRunId.set(runId, {
          ...resultsByRunId.get(runId),
          runId,
          ...(duration === undefined ? {} : { durationSeconds: duration }),
          ...(outcome === undefined ? {} : { outcome }),
        });
      }
    }
  });

  for (const [runId, result] of resultsByRunId) {
    const groupIndex = lastGroupIndexByRunId.get(runId);
    if (groupIndex !== undefined) {
      displays[groupIndex]?.push(result);
    }
  }

  return displays;
}

const ISO_TIMEZONE_SUFFIX = /(?:Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Parse a run's `created_at` into epoch milliseconds. The backend measures
 * `turn_duration` from this timestamp and reads offset-less values as UTC, so
 * the live elapsed time does the same instead of using the browser's zone.
 */
export function parseRunStartTime(createdAt: unknown): number | null {
  if (typeof createdAt !== "string") {
    return null;
  }
  const value = createdAt.trim();
  if (!value) {
    return null;
  }
  const time = Date.parse(
    ISO_TIMEZONE_SUFFIX.test(value) ? value : `${value}Z`,
  );
  return Number.isFinite(time) ? time : null;
}

export function formatRunDuration(
  value: number,
  formatter: RunDurationFormatter,
): string | null {
  const duration = normalizeDuration(value);
  if (duration === undefined) {
    return null;
  }
  if (duration === 0) {
    return formatter.lessThanSecond;
  }

  const hours = Math.floor(duration / 3600);
  const minutes = Math.floor((duration % 3600) / 60);
  const seconds = duration % 60;
  const parts: string[] = [];

  if (hours > 0) {
    parts.push(formatter.hours(hours));
  }
  if (minutes > 0) {
    parts.push(formatter.minutes(minutes));
  }
  if (seconds > 0) {
    parts.push(formatter.seconds(seconds));
  }

  return parts.join(formatter.separator);
}
