"use client";

import { useId } from "react";

import type { Sharing } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

import { useSynthStartCopy } from "./use-synth-start-copy";

/** The one choice that stays with a synth for good. */
export function WhoWillUseIt({
  value,
  onChange,
  disabled,
}: {
  value: Sharing;
  onChange: (value: Sharing) => void;
  disabled: boolean;
}) {
  const { user } = useAuth();
  const { sharing: labels } = useI18n().t.synths.create;
  const copy = useSynthStartCopy().who;
  const id = useId();
  return (
    <fieldset
      className="min-w-0 space-y-2"
      aria-describedby={`${id}-help`}
      disabled={disabled}
    >
      <legend className="font-semibold">{labels.label}</legend>
      <p
        id={`${id}-help`}
        className="text-muted-foreground text-[13px] leading-5"
      >
        {copy.help}
      </p>
      {(["private", "shared"] as const).map((sharing) => (
        <label
          data-theme-part="card"
          key={sharing}
          className="bg-card border-input has-checked:border-primary flex min-w-0 items-start gap-3 rounded-xl border p-3"
        >
          <input
            type="radio"
            className="shrink-0"
            name={`${id}-sharing`}
            aria-labelledby={`${id}-${sharing}-label`}
            aria-describedby={`${id}-${sharing}`}
            checked={value === sharing}
            onChange={() => onChange(sharing)}
          />
          <span className="min-w-0">
            <span
              id={`${id}-${sharing}-label`}
              className="block text-sm font-semibold"
            >
              {labels[sharing].label}
            </span>
            <span
              id={`${id}-${sharing}`}
              className="text-muted-foreground block space-y-1 text-[13px] leading-5"
            >
              <span className="block">{copy[sharing]}</span>
              {sharing === "shared" && user?.system_role !== "admin" && (
                <span className="block">{copy.administrator}</span>
              )}
            </span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}
