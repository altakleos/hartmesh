"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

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
              className="text-muted-foreground block text-[0.8125rem] leading-5"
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
  // Until somebody picks one, the window shows what holds, also when that changes.
  const [picked, setPicked] = useState<ServiceChoice | null>(null);
  const holds = row.choice ?? "without";
  const value = picked ?? holds;
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(false);
  const [busy, setBusy] = useState(false);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);
  const outcome = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (error) outcome.current?.scrollIntoView?.({ block: "nearest" });
  }, [error]);

  async function save() {
    if (live.current) return;
    const owner = new AbortController();
    live.current = owner;
    setBusy(true);
    setRetry(false);
    setError(null);
    const reread = () =>
      client.invalidateQueries({ queryKey: listKey, exact: true });
    /** The row as it was just read, or null where the list could not be read. */
    const now = () => {
      const list = client.getQueryState<PersonalGrantList>(listKey);
      return list?.status === "success"
        ? { row: list.data?.connections.find(isThis) }
        : null;
    };
    const isThis = (item: PersonalGrant) => item.service_id === row.service_id;
    try {
      // Another window may have changed it since this one was drawn.
      await reread();
      if (owner.signal.aborted) return;
      const found = now()?.row;
      if (found?.granted && found.choice && found.choice !== holds) {
        if (picked === found.choice) onClose();
        else {
          setPicked(null);
          setError(t.settings.tools.connection.changed);
        }
        return;
      }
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
        const read = now();
        if (!read) {
          setRetry(true);
          setError(t.agentInstances.unconfirmed);
          return;
        }
        if (read.row?.granted && read.row.choice === value) {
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
        // All but the buttons scrolls: nothing that comes into view lies under them.
        className="grid-rows-[minmax(0,1fr)_auto] overflow-hidden! [scrollbar-gutter:auto]!"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement)
            .querySelector<HTMLElement>("input:checked")
            ?.focus({ preventScroll: true });
        }}
      >
        <form
          className="min-h-0 space-y-3 overflow-y-auto overscroll-contain"
          id={form}
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <DialogTitle className="[overflow-wrap:anywhere]">
            {fmt(copy.title, { name: instance.name })}
          </DialogTitle>
          <ServiceChoiceFields
            service={row.name}
            words={words}
            value={value}
            onChange={(choice) => {
              if (live.current) return;
              setPicked(choice);
              setRetry(false);
              setError(null);
            }}
          />
          <p className="text-muted-foreground text-[0.8125rem] leading-5">
            {copy.counts}
          </p>
          {error && (
            <p ref={outcome} role="alert" className="text-bad text-sm">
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
