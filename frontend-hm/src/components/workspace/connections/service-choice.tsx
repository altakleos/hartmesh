"use client";

import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { InstanceApiError } from "@/core/agent-instances/api";
import { useConnectionCopy } from "@/core/connections/hooks";
import { entryText, fillEntry } from "@/core/connections/presentation";
import type { ServiceChoice, ServiceChoices } from "@/core/connections/types";
import { cn } from "@/lib/utils";

/** The mark beside a service's name in a list. */
export const ChoiceMark = ({ children }: { children?: string }) =>
  children ? (
    <Badge variant="outline" className="max-w-full whitespace-normal">
      {children}
    </Badge>
  ) : null;

/** How far an account may be used, in the words its service came with. */
export function ServiceChoiceFields({
  service,
  question,
  words,
  value,
  limit,
  refusal,
  onChange,
}: {
  service: string;
  question: string;
  words: ServiceChoices;
  value: ServiceChoice;
  /** Why "with" is shown and cannot be chosen. */
  limit?: string;
  /** Given when that reason has just refused a choice, and so is news. */
  refusal?: RefObject<HTMLParagraphElement | null>;
  onChange: (value: ServiceChoice) => void;
}) {
  const { t, language } = useConnectionCopy();
  const id = useId();
  const say = (text: { en: string; zh: string }) =>
    fillEntry(entryText(text, language) ?? "", {
      service,
      product: t.pages.appName,
    });
  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="mb-2 text-sm font-semibold [overflow-wrap:anywhere]">
        {question}
      </legend>
      {(["without", "with"] as const).map((choice) => {
        const closed = choice === "with" ? limit : undefined;
        return (
          <label
            data-theme-part="card"
            key={choice}
            className={cn(
              "bg-card border-input has-checked:border-primary flex min-w-0 items-start gap-3 rounded-xl border p-3",
              closed && "border-dashed",
            )}
          >
            <input
              type="radio"
              className="shrink-0"
              name={`${id}-choice`}
              aria-labelledby={`${id}-${choice}-name`}
              aria-describedby={`${id}-${choice}-text`}
              checked={value === choice}
              disabled={!!closed}
              onChange={() => onChange(choice)}
            />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              <span
                id={`${id}-${choice}-name`}
                className={cn(
                  "block text-sm font-semibold",
                  closed && "text-muted-foreground",
                )}
              >
                {say(words[choice].name)}
              </span>
              <span
                id={`${id}-${choice}-text`}
                className="text-muted-foreground block text-[0.8125rem] leading-5"
              >
                {closed && refusal ? (
                  <span ref={refusal} role="alert" className="text-bad">
                    {closed}
                  </span>
                ) : (
                  (closed ?? say(words[choice].text))
                )}
              </span>
            </span>
          </label>
        );
      })}
    </fieldset>
  );
}

/** Changes a choice that was saved: a person's, the company's or a synth's. */
export function ChangeServiceChoice({
  title,
  question,
  service,
  words,
  holds,
  limit,
  counts,
  read,
  save: send,
  refused,
  returnFocus,
  onClose,
}: {
  title: string;
  question: string;
  service: string;
  words: ServiceChoices;
  /** What the list has now, or null where nobody could read it. */
  holds: ServiceChoice | null;
  /** Why "with" cannot be chosen. There is nothing to save then. */
  limit?: string;
  /** From when a choice counts, and what it means. */
  counts: (value: ServiceChoice) => ReactNode;
  /** Reads the list again: null where the choice is gone, undefined where the list could not be read. */
  read: () => Promise<ServiceChoice | null | undefined>;
  save: (choice: ServiceChoice, signal: AbortSignal) => Promise<unknown>;
  refused: (failure: InstanceApiError | undefined) => string;
  returnFocus: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const { t, copy } = useConnectionCopy();
  const form = useId();
  // Until somebody picks one, the window shows what holds, also when that changes.
  const [picked, setPicked] = useState<ServiceChoice | null>(null);
  const value = limit ? "without" : (picked ?? holds ?? "without");
  const [error, setError] = useState<string | null>(null);
  // The choice itself says it then, and once is enough.
  const limitRefused = !!limit && error === limit;
  const [retry, setRetry] = useState(false);
  const [busy, setBusy] = useState(false);
  const live = useRef<AbortController | null>(null);
  useEffect(() => () => live.current?.abort(), []);
  const outcome = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (error) outcome.current?.scrollIntoView?.({ block: "nearest" });
  }, [error]);
  const done = useRef<HTMLButtonElement>(null);
  const limited = useRef(!!limit);
  useLayoutEffect(() => {
    const newly = !!limit && !limited.current;
    limited.current = !!limit;
    if (!newly) return;
    // "Save" and "with" can no longer hold the focus. A choice that stays keeps it.
    const at = document.activeElement;
    if (!(at instanceof HTMLInputElement) || at.disabled)
      done.current?.focus({ preventScroll: true });
  }, [limit]);

  async function save() {
    if (live.current) return;
    if (!picked && holds) {
      // Nobody asked for a change. What the window shows may be old by now.
      onClose();
      return;
    }
    const owner = new AbortController();
    live.current = owner;
    setBusy(true);
    setRetry(false);
    setError(null);
    try {
      // Another window may have changed it since this one was drawn.
      const now = await read();
      if (owner.signal.aborted) return;
      if (now && now !== holds) {
        if (picked === now) onClose();
        else {
          setPicked(null);
          setError(copy.synth.choice.changed);
        }
        return;
      }
      await send(value, owner.signal);
      await read();
      if (!owner.signal.aborted) onClose();
    } catch (cause) {
      if (owner.signal.aborted) return;
      const now = await read();
      if (owner.signal.aborted) return;
      const failure = cause instanceof InstanceApiError ? cause : undefined;
      if (!failure) {
        // The answer was lost on its way: the list says what became of it.
        if (now === undefined) {
          setRetry(true);
          setError(t.agentInstances.unconfirmed);
          return;
        }
        if (now === value) {
          onClose();
          return;
        }
      }
      setError(refused(failure));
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
            if (limit) onClose();
            else void save();
          }}
        >
          <DialogTitle className="[overflow-wrap:anywhere]">
            {title}
          </DialogTitle>
          <ServiceChoiceFields
            service={service}
            question={question}
            words={words}
            value={value}
            limit={limit}
            refusal={limitRefused ? outcome : undefined}
            onChange={(choice) => {
              if (live.current) return;
              setPicked(choice);
              setRetry(false);
              setError(null);
            }}
          />
          {!limit && (
            <p className="text-muted-foreground text-[0.8125rem] leading-5">
              {counts(value)}
            </p>
          )}
          {error && !limitRefused && (
            <p ref={outcome} role="alert" className="text-bad text-sm">
              {error}
            </p>
          )}
        </form>
        <DialogFooter className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] md:flex [&>button]:h-auto [&>button]:whitespace-normal">
          {limit ? (
            <Button ref={done} type="submit" form={form}>
              {t.connections.sheets.done}
            </Button>
          ) : (
            <>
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
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
