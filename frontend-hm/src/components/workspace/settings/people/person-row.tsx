import type { Ref } from "react";

import { Badge } from "@/components/ui/badge";
import { personInitials } from "@/components/workspace/person-identity";
import { type Account, dayText, fullName } from "@/core/people/accounts";
import { cn } from "@/lib/utils";

import { LowRow } from "../low-row";

import { usePeopleCopy } from "./copy";

/** What differs about somebody, the first that applies. */
function useQuietLine(person: Account) {
  const { copy, locale } = usePeopleCopy();
  const { state, work } = person;
  if (state === "off")
    return work?.state === "stopping"
      ? copy.row.stopping
      : work
        ? copy.row.unconfirmed
        : copy.row.off;
  if (state === "cannot_sign_in") return copy.row.barred;
  if (person.not_signed_in_yet) return copy.row.waiting;
  if (person.you) return copy.row.you;
  if (person.long_silent && person.last_sign_in_at)
    return copy.row.silent(dayText(person.last_sign_in_at, locale));
  return person.name ? person.email : "";
}

/** The initials, drawn weaker for whoever cannot come in. */
export function PersonPicture({
  person,
  out,
}: {
  person: Pick<Account, "name" | "email">;
  out: boolean;
}) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid size-8 shrink-0 place-items-center rounded-full border text-xs font-semibold",
        out ? "border-input text-muted-foreground" : "bg-accent text-primary",
      )}
    >
      {personInitials(person.name ?? person.email.slice(0, 1))}
    </span>
  );
}

export function PersonRow({
  person,
  open,
  buttonRef,
}: {
  person: Account;
  open: () => void;
  buttonRef: Ref<HTMLButtonElement>;
}) {
  const { copy } = usePeopleCopy();
  const line = useQuietLine(person);
  const name = fullName(person);
  return (
    <LowRow
      name={name}
      picture={<PersonPicture person={person} out={person.state === "off"} />}
      mark={
        person.administrator && (
          <Badge variant="outline" className="bg-accent text-primary">
            {copy.administrator}
          </Badge>
        )
      }
      state={
        person.work?.state === "unconfirmed" ? (
          <span className="text-warn">{line}</span>
        ) : (
          line
        )
      }
      linkSubject={name}
      links={[
        {
          label: copy.details,
          spoken: copy.detailsOf(name),
          onClick: open,
          buttonRef,
        },
      ]}
    />
  );
}
