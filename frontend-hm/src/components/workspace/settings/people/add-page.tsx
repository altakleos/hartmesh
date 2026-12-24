import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusBlock } from "@/components/ui/status-block";
import { WaitingButton } from "@/components/workspace/connections/parts";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import type { useAccounts } from "@/core/people/account-hooks";
import { type Accounts, fullName } from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import { NAME_LENGTH } from "./change-name";
import { TIGHT, usePeopleCopy } from "./copy";
import { ComesIntoView, Refusal } from "./refusal";

/** An address and a name; the account and its link follow. */
export function AddPage({
  data,
  acts,
  onMade,
  onDetails,
}: {
  data: Accounts;
  acts: Pick<
    ReturnType<typeof useAccounts>,
    "add" | "busy" | "problem" | "forget"
  >;
  onMade: (link: MadeLink) => void;
  /** Of somebody who is here already. */
  onDetails: (id: string) => void;
}) {
  const { copy, provider, providerName, supportURL } = usePeopleCopy();
  const id = useId();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [unsent, setUnsent] = useState("");
  const [tries, setTries] = useState(0);
  const field = useRef<HTMLInputElement>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const { busy, forget } = acts;
  const kind = acts.problem?.act === "add" ? acts.problem.kind : null;
  // What was refused on another visit is not said on this one.
  const first = useRef(forget);
  useEffect(() => first.current(), []);

  const wrongAddress =
    unsent || (kind === "not_an_address" && copy.add.noAddress);
  const wrongName = kind === "not_understood" && copy.refused.nameIsAddress;
  useEffect(() => {
    if (wrongAddress) field.current?.focus();
    else if (wrongName) nameField.current?.focus();
  }, [wrongAddress, wrongName]);
  const here = kind === "email_already_exists" || kind === "here";
  const typed = email.trim();
  const person = here
    ? data.people.find((row) => row.email.toLowerCase() === typed.toLowerCase())
    : undefined;
  const { seats } = data;
  const full =
    kind === "no_seats_left" || (seats !== null && seats.state !== "free");
  const failed =
    kind === "wrong_date"
      ? copy.refused.date
      : kind === "unsaved"
        ? copy.refused.unsaved
        : kind === "unread"
          ? copy.failed
          : kind && !here && !full && !wrongAddress && !wrongName
            ? copy.refused.add
            : "";
  const change = (set: (value: string) => void) => (value: string) => {
    set(value);
    setUnsent("");
    if (kind) forget();
  };
  function send() {
    if (busy) return;
    const wrong = !typed
      ? copy.add.empty
      : /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(typed)
        ? ""
        : copy.add.noAddress;
    setUnsent(wrong);
    setTries(tries + 1);
    if (wrong) field.current?.focus();
    else void acts.add(typed, name).then((link) => link && onMade(link));
  }
  return (
    <form
      className="flex flex-1 flex-col gap-4 text-sm"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      <div className="max-w-xl space-y-4">
        <div className="space-y-1.5">
          <label htmlFor={`${id}-email`} className="block font-semibold">
            {copy.add.email}
          </label>
          <Input
            ref={field}
            id={`${id}-email`}
            type="email"
            autoComplete="off"
            value={email}
            readOnly={busy}
            aria-invalid={!!wrongAddress || undefined}
            aria-describedby={wrongAddress ? `${id}-email-error` : undefined}
            onChange={(event) => change(setEmail)(event.target.value)}
          />
          {wrongAddress && (
            // The same one again stays, but is said anew.
            <Refusal key={tries} id={`${id}-email-error`}>
              {wrongAddress}
            </Refusal>
          )}
        </div>
        <div className="space-y-1.5">
          <label htmlFor={`${id}-name`} className="block font-semibold">
            {copy.name.label}
          </label>
          <Input
            ref={nameField}
            id={`${id}-name`}
            autoComplete="off"
            maxLength={NAME_LENGTH}
            value={name}
            readOnly={busy}
            aria-invalid={!!wrongName || undefined}
            aria-describedby={`${id}-hint`}
            onChange={(event) => change(setName)(event.target.value)}
          />
          <p id={`${id}-hint`} className="text-muted-foreground">
            {copy.add.nameHint}
          </p>
          {wrongName && <Refusal>{wrongName}</Refusal>}
        </div>
        {here && (
          <ComesIntoView when={kind}>
            <StatusBlock
              kind="incomplete"
              className={TIGHT}
              role="alert"
              title={copy.add.here(typed)}
              action={
                person && (
                  <Button
                    type="button"
                    variant="outline"
                    aria-label={copy.detailsOf(fullName(person))}
                    onClick={() => onDetails(person.id)}
                  >
                    {copy.details}
                  </Button>
                )
              }
            >
              {person?.state === "off" && <p>{copy.add.off(person.name)}</p>}
            </StatusBlock>
          </ComesIntoView>
        )}
        {full && (
          <ComesIntoView when={kind}>
            <div className="space-y-2">
              <p role="alert">{copy.full(seats?.allowed ?? 0, provider)}</p>
              <ProviderSupportLink
                provider={providerName}
                supportURL={supportURL}
              />
            </div>
          </ComesIntoView>
        )}
        {failed && <Refusal>{failed}</Refusal>}
      </div>
      <div className="mt-auto grid md:max-w-60">
        <WaitingButton
          type="submit"
          className="h-auto whitespace-normal"
          busy={busy}
          // The form sends, also at Enter in a field.
          onPress={() => undefined}
        >
          {busy ? copy.add.pending : copy.add.confirm}
        </WaitingButton>
      </div>
    </form>
  );
}
