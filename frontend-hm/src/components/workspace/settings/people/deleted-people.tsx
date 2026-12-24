import { ChevronRightIcon } from "lucide-react";
import { useId, useRef, useState, type RefObject } from "react";

import { ActionDialog } from "@/components/workspace/connections/parts";
import type { Told, useAccounts } from "@/core/people/account-hooks";
import {
  type Accounts,
  dayText,
  type Deleted,
  firstName,
  fullName,
} from "@/core/people/accounts";
import { cn } from "@/lib/utils";

import { LowRow } from "../low-row";

import { usePeopleCopy } from "./copy";
import { PersonPicture } from "./person-row";
import { Refusal } from "./refusal";

type Props = {
  accounts: Accounts;
  acts: Pick<
    ReturnType<typeof useAccounts>,
    "busy" | "problem" | "forget" | "carry"
  >;
  /** Where the focus goes once the row that asked is gone. */
  fallback: RefObject<HTMLElement | null>;
};

/** The folded group after the list: who is kept out since the deletion. */
export function DeletedPeople({
  accounts,
  acts,
  unfold,
  fallback,
}: Props & {
  /** The deletion that was just made: whoever made it finds the person here. */
  unfold: Told | null;
}) {
  const { copy, locale } = usePeopleCopy();
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [unfolded, setUnfolded] = useState<Told | null>(null);
  if (unfold && unfold !== unfolded) {
    setUnfolded(unfold);
    setOpen(true);
  }
  const [askedId, setAskedId] = useState<string | null>(null);
  const asker = useRef<HTMLButtonElement>(null);
  const [askedFrom] = useState(() => ({
    get current(): HTMLElement | null {
      return asker.current?.isConnected ? asker.current : fallback.current;
    },
  }));
  const { deleted } = accounts;
  const asked = deleted.find(({ id }) => id === askedId);
  if (askedId && !asked) setAskedId(null);
  return (
    <div>
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          className="flex min-h-11 items-center gap-2 text-left font-semibold"
          onClick={() => setOpen(!open)}
        >
          <ChevronRightIcon
            aria-hidden="true"
            className={cn("size-4 shrink-0", open && "rotate-90")}
          />
          {copy.deleted.group(deleted.length)}
        </button>
      </h3>
      <ul id={listId} hidden={!open}>
        {open &&
          deleted.map((row) => (
            <LowRow
              key={row.id}
              name={fullName(row)}
              picture={<PersonPicture person={row} out />}
              state={
                row.deleted_at &&
                copy.deleted.on(dayText(row.deleted_at, locale))
              }
              linkSubject={fullName(row)}
              links={
                row.may.includes("let_in") || row.why_not.let_in
                  ? [
                      {
                        label: copy.letIn.button,
                        spoken: copy.letIn.spoken(fullName(row)),
                        onClick: (button) => {
                          asker.current = button;
                          acts.forget();
                          setAskedId(row.id);
                        },
                      },
                    ]
                  : []
              }
            />
          ))}
      </ul>
      {asked && (
        <LetIn
          key={asked.id}
          person={asked}
          accounts={accounts}
          acts={acts}
          returnFocus={askedFrom}
          close={() => {
            acts.forget();
            setAskedId(null);
          }}
        />
      )}
    </div>
  );
}

function LetIn({
  person,
  accounts: { seats },
  acts: { busy, problem, carry },
  returnFocus,
  close,
}: Omit<Props, "fallback"> & {
  person: Deleted;
  returnFocus: RefObject<HTMLElement | null>;
  close: () => void;
}) {
  const { copy, provider } = usePeopleCopy();
  const full = fullName(person);
  const kind = problem?.id === person.id ? problem.kind : null;
  // The refusal is the newer answer, until the list is read again.
  const why = [kind, person.why_not.let_in].find(
    (code) => code === "no_seat" || code === "address_taken",
  );
  const window = {
    title: copy.letIn.title(full),
    onClose: close,
    busy,
    returnFocus,
    narrow: true,
    // Its button goes, so the focus starts at the title again.
    view: why ?? "question",
  };
  if (why)
    return (
      <ActionDialog {...window} confirm={copy.close}>
        <p>
          {why === "no_seat"
            ? copy.full(seats?.allowed ?? 0, provider)
            : copy.letIn.taken(person.email)}
        </p>
      </ActionDialog>
    );
  return (
    <ActionDialog
      {...window}
      confirm={copy.letIn.button}
      cancelBelow
      onConfirm={() => void carry(person, "let_in")}
    >
      <p>{copy.letIn.explains(firstName(person), !!seats)}</p>
      {kind && (
        <Refusal>
          {kind === "unsaved"
            ? copy.refused.unsaved
            : kind === "unread"
              ? copy.failed
              : copy.refused.letIn(full)}
        </Refusal>
      )}
    </ActionDialog>
  );
}
