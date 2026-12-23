import { type RefObject, useId, useState } from "react";

import { Input } from "@/components/ui/input";
import { ActionDialog } from "@/components/workspace/connections/parts";
import type { Account } from "@/core/people/accounts";

import { usePeopleCopy } from "./copy";

/** What the Gateway keeps of a name. */
export const NAME_LENGTH = 200;

/** Gives somebody a name, corrects it, or takes it away. */
export function ChangeName({
  person,
  busy,
  error,
  returnFocus,
  onTyped,
  onClose,
  onSave,
}: {
  person: Account;
  busy: boolean;
  error: string;
  returnFocus: RefObject<HTMLElement | null>;
  onTyped: () => void;
  onClose: () => void;
  onSave: (name: string | null) => void;
}) {
  const { copy } = usePeopleCopy();
  const id = useId();
  const [name, setName] = useState(person.name ?? "");
  return (
    <ActionDialog
      title={person.name ? copy.name.change : copy.name.add}
      confirm={copy.name.confirm}
      cancelBelow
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
        <label htmlFor={id} className="text-sm font-semibold">
          {copy.name.label}
        </label>
        <Input
          id={id}
          data-first
          autoComplete="off"
          maxLength={NAME_LENGTH}
          value={name}
          readOnly={busy}
          aria-describedby={`${id}-hint`}
          onChange={(event) => {
            setName(event.target.value);
            onTyped();
          }}
        />
        <p id={`${id}-hint`} className="text-muted-foreground text-sm">
          {copy.name.hint}
        </p>
      </div>
      {error && (
        <p role="alert" className="text-bad">
          {error}
        </p>
      )}
    </ActionDialog>
  );
}
