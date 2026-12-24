"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  choosePersonalGrant,
  type PersonalGrant,
  type PersonalGrantList,
  type ServiceChoice,
  type ServiceChoices,
} from "@/core/agent-instances/connections";
import { useAuth } from "@/core/auth/AuthProvider";
import { refusal, useConnectionCopy } from "@/core/connections/hooks";
import { entryText, fillEntry } from "@/core/connections/presentation";

/** How far a synth may go with an account, in the words its service came with. */
export function ServiceChoiceFields({
  service,
  words,
  value,
  onChange,
}: {
  service: string;
  words: ServiceChoices;
  value: ServiceChoice;
  onChange: (value: ServiceChoice) => void;
}) {
  const { t, language } = useConnectionCopy();
  const id = useId();
  const values = { service, product: t.pages.appName };
  const say = (text: { en: string; zh: string }) =>
    fillEntry(entryText(text, language) ?? "", values);
  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="mb-2 text-sm font-semibold">
        {fillEntry(t.connections.synth.choice.question, values)}
      </legend>
      {(["without", "with"] as const).map((choice) => (
        <label
          data-theme-part="card"
          key={choice}
          className="bg-card border-input has-checked:border-primary flex min-w-0 items-start gap-3 rounded-xl border p-3"
        >
          <input
            type="radio"
            className="shrink-0"
            name={`${id}-choice`}
            aria-labelledby={`${id}-${choice}-name`}
            aria-describedby={`${id}-${choice}-text`}
            checked={value === choice}
            onChange={() => onChange(choice)}
          />
          <span className="min-w-0 [overflow-wrap:anywhere]">
            <span
              id={`${id}-${choice}-name`}
              className="block text-sm font-semibold"
            >
              {say(words[choice].name)}
            </span>
            <span
              id={`${id}-${choice}-text`}
              className="text-muted-foreground block text-[13px] leading-5"
            >
              {say(words[choice].text)}
            </span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** Changes the choice of one account that is switched on for a synth. */
export function ChangeServiceChoice({
  instance,
  row,
  words,
  listKey,
  returnFocus,
  onClose,
}: {
  instance: { id: string; name: string };
  row: PersonalGrant;
  words: ServiceChoices;
  listKey: readonly unknown[];
  returnFocus: React.RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const { t, fmt } = useConnectionCopy(row.name);
  const { user } = useAuth();
  const client = useQueryClient();
  const copy = t.connections.synth.choice;
  const form = useId();
  const [value, setValue] = useState<ServiceChoice>(row.choice ?? "without");
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(false);
  const [busy, setBusy] = useState(false);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);

  async function save() {
    if (live.current) return;
    const owner = new AbortController();
    live.current = owner;
    setBusy(true);
    setRetry(false);
    setError(null);
    const reread = () =>
      client.invalidateQueries({ queryKey: listKey, exact: true });
    try {
      await choosePersonalGrant(
        instance.id,
        row.service_id,
        value,
        owner.signal,
      );
      await reread();
      if (!owner.signal.aborted) onClose();
    } catch (cause) {
      if (owner.signal.aborted) return;
      await reread();
      if (owner.signal.aborted) return;
      const failure = cause instanceof InstanceApiError ? cause : undefined;
      if (!failure) {
        // The answer was lost on its way: the list says what became of it.
        const list = client.getQueryState<PersonalGrantList>(listKey);
        if (list?.status !== "success") {
          setRetry(true);
          setError(t.agentInstances.unconfirmed);
          return;
        }
        const now = list.data?.connections.find(
          ({ service_id }) => service_id === row.service_id,
        );
        if (now?.granted && now.choice === value) {
          onClose();
          return;
        }
      }
      const reason = failure?.reason;
      setError(
        reason === "not-available" || reason === "unavailable"
          ? t.synths.refusals[reason]
          : reason === "not-switched-on" || reason === "no-choice"
            ? fmt(copy.refused[reason], { name: instance.name })
            : fmt(
                refusal(
                  t.connections,
                  reason,
                  user?.system_role === "admin",
                  failure?.extra,
                ),
              ),
      );
    } finally {
      if (!owner.signal.aborted) {
        live.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !live.current && onClose()}>
      <DialogContent
        returnFocus={returnFocus}
        aria-describedby={undefined}
        showCloseButton={false}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement)
            .querySelector<HTMLElement>("input:checked")
            ?.focus({ preventScroll: true });
        }}
      >
        <DialogTitle className="[overflow-wrap:anywhere]">
          {fmt(copy.title, { name: instance.name })}
        </DialogTitle>
        <form
          className="min-h-0 space-y-3 overflow-y-auto"
          id={form}
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <ServiceChoiceFields
            service={row.name}
            words={words}
            value={value}
            onChange={(choice) => {
              if (live.current) return;
              setValue(choice);
              setRetry(false);
              setError(null);
            }}
          />
          <p className="text-muted-foreground text-[13px] leading-5">
            {copy.counts}
          </p>
          {error && (
            <p role="alert" className="text-bad text-sm">
              {error}
            </p>
          )}
        </form>
        <DialogFooter className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] md:flex [&>button]:h-auto [&>button]:whitespace-normal">
          <Button
            type="button"
            variant="outline"
            aria-disabled={busy}
            onClick={() => !live.current && onClose()}
          >
            {t.common.cancel}
          </Button>
          <Button type="submit" form={form} aria-disabled={busy}>
            {retry ? t.agentInstances.retry : t.common.save}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
