"use client";

import { ClockIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { usePersonName } from "@/components/workspace/person-name";
import {
  ScheduledTaskScheduleInput,
  type ScheduleValue,
} from "@/components/workspace/scheduled-task-schedule-input";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { whenChoices, type When } from "@/core/synth-tasks/form";

export function TaskWhen({
  when,
  doer,
  reviewed,
  same,
  initial,
  submitted,
  refusal,
  choose,
  onSchedule,
  onPreviewPending,
  onDirty,
  startChat,
}: {
  when: When;
  doer: SynthView | null;
  reviewed: boolean;
  /** The assistant answers in a conversation that exists. */
  same: boolean;
  initial: ScheduleValue;
  submitted: boolean;
  refusal?: ReactNode;
  choose: (when: When) => void;
  onSchedule: (schedule: ScheduleValue) => void;
  onPreviewPending: (pending: boolean) => void;
  onDirty: () => void;
  /** Absent for a task that exists. It keeps its times and cannot become one for now. */
  startChat?: () => void;
}) {
  const { t, locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const owner = usePersonName(
    doer && !isOwner(doer) ? (doer.owner_id ?? "") : "",
  );
  const choices = whenChoices(doer).filter(
    (choice) => !!startChat || choice !== "now",
  );
  const result = (once: boolean) =>
    doer
      ? !once
        ? copy.resultWaitsEach
        : reviewed
          ? copy.resultReviewed
          : copy.resultWaits
      : same
        ? null
        : once
          ? copy.answerOnce
          : copy.answerEach;
  return (
    <div className="grid min-w-0 grid-cols-1 gap-3">
      {choices.length ? (
        <fieldset className="min-w-0">
          <legend className="mb-2 font-semibold">{copy.when}</legend>
          <div
            className="bg-muted grid rounded-lg p-1"
            style={{
              gridTemplateColumns: `repeat(${choices.length}, minmax(0, 1fr))`,
            }}
          >
            {choices.map((choice) => (
              <label
                key={choice}
                className="control-target has-focus-visible:outline-primary has-checked:bg-surface relative flex items-center justify-center rounded-md px-1 text-center has-checked:font-semibold has-checked:shadow-sm has-focus-visible:outline-2"
              >
                <input
                  className="absolute! inset-0 size-full! opacity-0"
                  type="radio"
                  name="when"
                  checked={when === choice}
                  onChange={() => choose(choice)}
                />
                {copy[choice]}
              </label>
            ))}
          </div>
        </fieldset>
      ) : (
        doer && (
          <div className="grid gap-2 wrap-anywhere">
            <h2 className="font-semibold">{copy.when}</h2>
            <p>{copy.colleague(doer.name, owner ?? "…")}</p>
          </div>
        )
      )}
      {when === "now" && choices.length > 0 && doer && (
        <p className="text-muted-foreground text-sm wrap-anywhere">
          {(reviewed ? copy.startsReviewed : copy.starts)(doer.name)}
        </p>
      )}
      {/* It stays in the page, so that its times are there when they are wanted again. */}
      <div hidden={when === "now"}>
        <ScheduledTaskScheduleInput
          initial={initial}
          timing={when === "once" ? "once" : "repeats"}
          dailyAtMost={!!doer}
          submitted={submitted}
          onChange={onSchedule}
          onPreviewPending={onPreviewPending}
          onDirty={onDirty}
          box={({ once, schedule, zone, first, next }) => (
            <div className="flex gap-2.5">
              <ClockIcon
                aria-hidden
                className="text-primary mt-0.5 size-4 shrink-0"
              />
              <div className="grid min-w-0 gap-1">
                <p>
                  {once
                    ? copy.runsOnce(first ?? "", zone)
                    : copy.runs(schedule, zone) +
                      (first ? copy.first(first) : "") +
                      (next ? ` ${next}` : "")}
                </p>
                {result(once) && <p>{result(once)}</p>}
              </div>
            </div>
          )}
        />
      </div>
      {refusal}
      {!doer && startChat && (
        <p className="text-muted-foreground text-sm wrap-anywhere">
          {copy.chatBefore(t.pages.appName)}
          <Button
            type="button"
            variant="link"
            className="inline h-auto min-h-0 p-0 text-sm whitespace-normal underline"
            onClick={startChat}
          >
            {copy.chatLink}
          </Button>
          {copy.chatAfter}
        </p>
      )}
    </div>
  );
}
