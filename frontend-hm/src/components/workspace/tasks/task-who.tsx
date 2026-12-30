"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";

import {
  activeConnectionsWithChoice,
  useInstanceConnections,
} from "@/core/agent-instances/connections";
import { isOwner, type SynthView } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";

import { FieldError } from "./field-error";
import { SwitchRow } from "./task-open";

export const SELECT =
  "control-target bg-surface border-(--control) aria-invalid:border-destructive w-full min-w-0 rounded-lg border px-3 text-base";

/** Who does the task, and what follows from that for everybody else. */
export function TaskWho({
  who,
  doer,
  synths,
  fixed,
  error,
  open,
  choose,
  turn,
  control,
}: {
  who: string | null;
  doer: SynthView | null;
  synths: SynthView[];
  /** The task exists, and who does it stays. */
  fixed: boolean;
  error?: string;
  /** Whether the task is for more people than its giver; undefined where nobody said. */
  open: boolean | undefined;
  choose: (who: string | null) => void;
  /** Without it the box only says how it is. */
  turn?: (open: boolean) => void;
  control?: RefObject<HTMLButtonElement | null>;
}) {
  const { t, locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const id = useId();
  const chosen = useRef(false);
  const [heard, setHeard] = useState("");
  const marked = (synth: SynthView) =>
    `${synth.name} · ${t.synths.sharing[synth.sharing]}`;
  // Somebody can lose the synth that is chosen. It stays the one that is named.
  const listed =
    doer && !synths.some((synth) => synth.id === doer.id)
      ? [...synths, doer]
      : synths;
  const groups = [
    [copy.yours, listed.filter((synth) => isOwner(synth))],
    [copy.shared, listed.filter((synth) => !isOwner(synth))],
  ] as const;
  const shared = doer?.sharing === "shared";
  /** Somebody is chosen of whom only the address is known. */
  const unknown = !!who && !doer;
  const opens = (all: boolean) =>
    all && doer ? copy.everyoneOpens(doer.name) : copy.onlyYouOpen;
  const said = !doer
    ? unknown
      ? []
      : [copy.seenByYou]
    : [
        ...(shared && open === undefined ? [] : [opens(shared && !!open)]),
        ...(doer.memory_enabled === false
          ? []
          : [(shared ? copy.remembers : copy.remembersAlone)(doer.name)]),
      ];
  // Heard when it changes, which can be after a question that was asked first.
  const before = useRef({ who, open });
  const opened = opens(!!open);
  useEffect(() => {
    const was = before.current;
    before.current = { who, open };
    if (who && was.who === who && was.open !== open) {
      // The focused switch already announces its updated description.
      const described =
        document.activeElement?.getAttribute("aria-describedby");
      setHeard(described === `${id}-said` ? "" : opened);
    }
  }, [id, who, open, opened]);
  // Read out as one, and only after somebody else was chosen.
  const settled = (uses: string[]) => {
    if (!chosen.current) return;
    chosen.current = false;
    setHeard([...said, ...uses].join(" "));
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
          <p>{doer ? marked(doer) : t.pages.appName}</p>
          <FieldError id={`${id}-error`}>{error}</FieldError>
          <p className="text-muted-foreground text-sm">{copy.fixed}</p>
        </div>
      )}
      {!listed.length && error && (
        <div tabIndex={-1} data-invalid className="outline-none">
          <FieldError id={`${id}-error`}>{error}</FieldError>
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
            aria-describedby={`${error ? `${id}-error ` : ""}${id}-said ${id}-uses`}
            onChange={(event) => {
              chosen.current = true;
              choose(event.target.value || null);
            }}
          >
            {unknown && (
              // Without it the browser would show the first one as chosen.
              <option value={who} disabled hidden>
                …
              </option>
            )}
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
                          ? copy.noOwner(marked(synth))
                          : synth.status !== "active"
                            ? copy.paused(marked(synth))
                            : marked(synth)}
                      </option>
                    ))}
                  </optgroup>
                ),
            )}
          </select>
          <FieldError id={`${id}-error`}>{error}</FieldError>
        </>
      )}
      <div hidden={!said.length} className="min-w-0 rounded-lg border p-3">
        <SwitchRow
          id={`${id}-said`}
          lines={said}
          open={!!open}
          turn={shared ? turn : undefined}
          control={control}
        />
      </div>
      <div
        id={`${id}-uses`}
        className="text-muted-foreground text-sm wrap-anywhere empty:hidden"
      >
        {doer ? (
          <SynthUses key={doer.id} synth={doer} settled={settled} />
        ) : (
          !unknown && (
            <Uses
              lines={[copy.productUses(t.pages.appName)]}
              settled={settled}
            />
          )
        )}
      </div>
      <p role="status" className="sr-only">
        {heard}
      </p>
    </div>
  );
}

function SynthUses({
  synth,
  settled,
}: {
  synth: SynthView;
  settled: (lines: string[]) => void;
}) {
  const { t, locale } = useI18n();
  const copy = taskFormTranslations(locale);
  const { query, data } = useInstanceConnections(synth);
  const names = [
    ...new Set(
      activeConnectionsWithChoice(
        data?.connections ?? [],
        t.connections.company.choice.named,
        locale === "zh-CN" ? "zh" : "en",
        t.pages.appName,
      ),
    ),
  ].sort((a, b) => a.localeCompare(b, locale));
  return (
    <Uses
      ready={!query.isPending}
      settled={settled}
      lines={names.length ? [copy.synthUses(synth.name, names)] : []}
    />
  );
}

function Uses({
  lines,
  ready = true,
  settled,
}: {
  lines: string[];
  ready?: boolean;
  settled: (lines: string[]) => void;
}) {
  useEffect(() => {
    if (ready) settled(lines);
  });
  return lines.map((line) => <p key={line}>{line}</p>);
}
