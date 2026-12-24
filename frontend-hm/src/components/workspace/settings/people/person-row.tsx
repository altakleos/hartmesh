import type { Ref } from "react";

import { Badge } from "@/components/ui/badge";
import { personInitials } from "@/components/workspace/person-identity";
import { type Account, dayText, fullName } from "@/core/people/accounts";
import { cn } from "@/lib/utils";

import { LowRow } from "../low-row";

import { usePeopleCopy } from "./copy";
import { type LinkActs, useLinkProblem } from "./new-link";

/** What differs about somebody, the first that applies. */
function useQuietLine(person: Account) {
  const { copy, locale } = usePeopleCopy();
  const { state, work, link } = person;
  if (state === "off")
    return work?.state === "stopping"
      ? copy.row.stopping
      : work
        ? copy.row.unconfirmed
        : copy.row.off;
  if (state === "cannot_sign_in") return copy.row.barred;
  if (link?.state === "over") return copy.row.linkOver;
  if (link?.kind === "new") return copy.row.linkOpen;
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
  acts,
  inFront,
  making,
  newLink,
  linkRef,
}: {
  person: Account;
  open: () => void;
  buttonRef: Ref<HTMLButtonElement>;
  acts: LinkActs;
  /** A window about this person is open, and says what went wrong. */
  inFront: boolean;
  /** Its link is on the way. */
  making: boolean;
  newLink: () => void;
  linkRef: Ref<HTMLButtonElement>;
}) {
  const { copy, t } = usePeopleCopy();
  const line = useQuietLine(person);
  const refusal = useLinkProblem(person, acts);
  const name = fullName(person);
  const warns =
    person.work?.state === "unconfirmed" ||
    (person.state === "on" && person.link?.state === "over");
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
      state={warns ? <span className="text-warn">{line}</span> : line}
      refusal={!inFront && refusal}
      linkSubject={name}
      links={[
        ...(person.link && person.may.includes("new_link")
          ? [
              {
                id: "link",
                label: making ? t.common.loading : copy.link.button,
                spoken: copy.link.spoken(name),
                held: acts.busy,
                onClick: newLink,
                buttonRef: linkRef,
              },
            ]
          : []),
        {
          id: "details",
          label: copy.details,
          spoken: copy.detailsOf(name),
          onClick: open,
          buttonRef,
        },
      ]}
    />
  );
}
