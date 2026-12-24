"use client";

import { useEffect, useId, useRef, useState } from "react";

import { usePersonName } from "@/components/workspace/person-name";
import {
  activeConnectionNames,
  useInstanceConnections,
} from "@/core/agent-instances/connections";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";

import { FieldError } from "./field-error";

export const SELECT =
  "control-target bg-surface border-(--control) aria-invalid:border-destructive w-full min-w-0 rounded-lg border px-3 text-base";

/** Who does the task, and what follows from that for everybody else. */
export function TaskWho({
  who,
  doer,
  synths,
  reviewed,
  fixed,
  error,
  choose,
}: {
  who: string | null;
  doer: SynthView | null;
  synths: SynthView[];
  /** Undefined until the synth's brief was read. */
  reviewed: boolean | undefined;
  /** The task exists, and who does it stays. */
  fixed: boolean;
  error?: string;
  choose: (who: string | null) => void;
}) {
  const { t, locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const id = useId();
  const chosen = useRef(false);
  const [heard, setHeard] = useState("");
  // Somebody can lose the synth that is chosen. It stays the one that is named.
  const listed =
    doer && !synths.some((synth) => synth.id === doer.id)
      ? [...synths, doer]
      : synths;
  const groups = [
    [copy.yours, listed.filter((synth) => isOwner(synth))],
    [copy.shared, listed.filter((synth) => !isOwner(synth))],
  ] as const;
  // Read out as one, and only after somebody else was chosen.
  const settled = (lines: string) => {
    if (!chosen.current) return;
    chosen.current = false;
    setHeard(lines);
  };
  return (
    <div className="grid min-w-0 gap-1.5">
      {listed.length > 0 && fixed && (
        <div
          tabIndex={-1}
          data-invalid={!!error || undefined}
          className="grid gap-1.5 wrap-anywhere outline-none"
        >
          <h2 className="font-semibold">{copy.who}</h2>
          <p>
            {doer
              ? `${doer.name} · ${t.synths.sharing[doer.sharing]}`
              : t.pages.appName}
          </p>
          <FieldError id={`${id}-error`}>{error}</FieldError>
          <p className="text-muted-foreground text-sm">{copy.fixed}</p>
        </div>
      )}
      {listed.length > 0 && !fixed && (
        <>
          <label className="font-semibold" htmlFor={`${id}-who`}>
            {copy.who}
          </label>
          <select
            id={`${id}-who`}
            data-theme-part="field"
            className={SELECT}
            value={who ?? ""}
            aria-invalid={!!error}
            aria-describedby={`${error ? `${id}-error ` : ""}${id}-lines`}
            onChange={(event) => {
              chosen.current = true;
              choose(event.target.value || null);
            }}
          >
            <option value="">{t.pages.appName}</option>
            {groups.map(
              ([label, entries]) =>
                entries.length > 0 && (
                  <optgroup key={label} label={label}>
                    {entries.map((synth) => (
                      <option
                        key={synth.id}
                        value={synth.id}
                        disabled={
                          synth.owner_id === null || synth.status !== "active"
                        }
                      >
                        {synth.owner_id === null
                          ? copy.noOwner(synth.name)
                          : synth.status !== "active"
                            ? copy.paused(synth.name)
                            : synth.name}
                      </option>
                    ))}
                  </optgroup>
                ),
            )}
          </select>
          <FieldError id={`${id}-error`}>{error}</FieldError>
        </>
      )}
      <div
        id={`${id}-lines`}
        className="text-muted-foreground grid gap-1.5 text-sm wrap-anywhere"
      >
        {doer ? (
          <SynthLines
            key={doer.id}
            synth={doer}
            reviewed={reviewed}
            settled={settled}
          />
        ) : (
          <Lines
            lines={[copy.seenByYou, copy.productUses(t.pages.appName)]}
            settled={settled}
          />
        )}
      </div>
      <p role="status" className="sr-only">
        {heard}
      </p>
    </div>
  );
}

function SynthLines({
  synth,
  reviewed,
  settled,
}: {
  synth: SynthView;
  reviewed: boolean | undefined;
  settled: (lines: string) => void;
}) {
  const { locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const mine = isOwner(synth);
  const owner = usePersonName(mine ? "" : (synth.owner_id ?? ""));
  const { query, data } = useInstanceConnections(synth);
  const names = [
    ...new Set(activeConnectionNames(data?.connections ?? [])),
  ].sort((a, b) => a.localeCompare(b, locale));
  return (
    <Lines
      ready={
        !query.isPending && (mine || (owner !== null && reviewed !== undefined))
      }
      settled={settled}
      lines={[
        mine
          ? synth.sharing === "shared"
            ? copy.seenShared(synth.name)
            : copy.seenPrivate
          : copy.seenOther(synth.name, owner ?? "…", !!reviewed),
        ...(names.length ? [copy.synthUses(synth.name, names)] : []),
      ]}
    />
  );
}

function Lines({
  lines,
  ready = true,
  settled,
}: {
  lines: string[];
  ready?: boolean;
  settled: (lines: string) => void;
}) {
  const whole = lines.join(" ");
  useEffect(() => {
    if (ready) settled(whole);
  });
  return lines.map((line) => <p key={line}>{line}</p>);
}
