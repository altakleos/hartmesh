import { type RefObject, useEffect, useId, useRef, useState } from "react";

import { Input } from "@/components/ui/input";
import { ActionDialog } from "@/components/workspace/connections/parts";
import type { Account } from "@/core/people/accounts";

import { usePeopleCopy } from "./copy";
import { Refusal } from "./refusal";

/** What the Gateway keeps of a name. */
export const NAME_LENGTH = 200;

/** Gives somebody, or oneself, a name, corrects it, or takes it away. */
export function ChangeName({
  person,
  busy,
  error,
  refused,
  returnFocus,
  onTyped,
  onClose,
  onSave,
}: {
  person: Pick<Account, "name" | "email">;
  busy: boolean;
  error: string;
  /** Whether that is about the name itself. */
  refused: boolean;
  returnFocus: RefObject<HTMLElement | null>;
  onTyped: () => void;
  onClose: () => void;
  onSave: (name: string | null) => void;
}) {
  const { copy } = usePeopleCopy();
  const id = useId();
  const [name, setName] = useState(person.name ?? "");
  const field = useRef<HTMLInputElement>(null);
  const wrong = refused && error !== "";
  useEffect(() => {
    if (wrong && !busy) field.current?.focus();
  }, [wrong, busy]);
  return (
    <ActionDialog
      title={person.name ? copy.name.change : copy.name.add}
      confirm={copy.name.confirm}
      cancelBelow
      narrow
      busy={busy}
      returnFocus={returnFocus}
      onClose={onClose}
      onConfirm={() => {
        const typed = name.trim() || null;
        if (typed === person.name) onClose();
        else onSave(typed);
      }}
    >
      <p className="text-muted-foreground [overflow-wrap:anywhere]">
        {person.email}
      </p>
      <div className="space-y-1.5">
        <label htmlFor={id} className="block text-sm font-semibold">
          {copy.name.label}
        </label>
        <Input
          ref={field}
          id={id}
          data-first
          autoComplete="off"
          maxLength={NAME_LENGTH}
          value={name}
          readOnly={busy}
          aria-invalid={wrong || undefined}
          aria-describedby={wrong ? `${id}-error ${id}-hint` : `${id}-hint`}
          onChange={(event) => {
            setName(event.target.value);
            onTyped();
          }}
        />
        {wrong && <Refusal id={`${id}-error`}>{error}</Refusal>}
        <p id={`${id}-hint`} className="text-muted-foreground text-sm">
          {copy.name.hint}
        </p>
      </div>
      {error && !wrong && <Refusal>{error}</Refusal>}
    </ActionDialog>
  );
}
