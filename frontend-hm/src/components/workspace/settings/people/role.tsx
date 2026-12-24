import { type RefObject, useId, useState } from "react";

import { ActionDialog } from "@/components/workspace/connections/parts";
import type { ActProblem } from "@/core/people/account-hooks";
import {
  type Account,
  dayText,
  firstName,
  fullName,
  type RoleAct,
} from "@/core/people/accounts";

import { usePeopleCopy } from "./copy";
import { OwnPassword, useProofProblem } from "./own-password";
import { Refusal } from "./refusal";

/** Where the role of somebody comes from; null where there is no more to say than the mark. */
export function useRoleSource({ administrator }: Account) {
  const { copy, locale, who, provider, providerFirst } = usePeopleCopy();
  switch (administrator?.set_by) {
    case "here": {
      const { by = null, at } = administrator;
      return copy.role.madeBy(who(by), at ? dayText(at, locale) : null);
    }
    case "start":
      return copy.role.start;
    case "provider":
      return copy.facts.byProvider(provider);
    case "claim":
      return `${copy.role.is}${copy.role.claim(providerFirst)}`;
    default:
      return null;
  }
}

/** Why nobody here can change the role, where the source does not say it. */
export function useRoleReason(person: Account) {
  const { copy, providerFirst } = usePeopleCopy();
  const { why_not: why, administrator } = person;
  if (why.no_longer_administrator === "last_administrator")
    return copy.role.last(fullName(person));
  // Whoever can't come in anyway is not asked about.
  if (administrator || person.state !== "on") return null;
  if (why.make_administrator === "claim_decides")
    return copy.role.claim(providerFirst);
  return why.make_administrator === "role_limit"
    ? copy.role.limit(providerFirst, firstName(person))
    : null;
}

/** Shown in the reader's own Details while no other account has the role. */
export function useOnlyOne(person: Account) {
  const { copy, provider } = usePeopleCopy();
  if (
    person.own_password_for_role === undefined ||
    person.why_not.turn_off !== "self_only_administrator" ||
    person.administrator?.set_by === "claim"
  )
    return null;
  return copy.role.only(person.sign_in === "password" ? provider : null);
}

/** Before somebody becomes an administrator, or is one no longer. */
export function RoleQuestion({
  person,
  act,
  passwords,
  busy,
  problem,
  returnFocus,
  onTyped,
  onClose,
  onConfirm,
}: {
  person: Account;
  act: RoleAct;
  /** Whether people sign in with passwords here, and so need links. */
  passwords: boolean;
  busy: boolean;
  problem: ActProblem | null;
  returnFocus: RefObject<HTMLElement | null>;
  onTyped: () => void;
  onClose: () => void;
  onConfirm: (ownPassword?: string) => void;
}) {
  const { copy } = usePeopleCopy();
  const id = useId();
  const [password, setPassword] = useState("");
  const kind =
    problem?.id === person.id && problem.act === act ? problem.kind : undefined;
  // The Gateway can want it though the list did not say so.
  const [wanted, setWanted] = useState(person.own_password_for_role ?? false);
  if (kind === "own_password_required" && !wanted) setWanted(true);
  const full = fullName(person);
  const make = act === "make_administrator";
  const proof = useProofProblem(kind);
  const error =
    proof ??
    (!kind
      ? ""
      : kind === "last_administrator"
        ? copy.role.last(full)
        : kind === "unsaved"
          ? copy.refused.unsaved
          : kind === "unread"
            ? copy.failed
            : copy.role.failed);
  return (
    <ActionDialog
      title={make ? copy.role.makeTitle(full) : copy.role.backTitle(full)}
      confirm={make ? copy.role.make : copy.role.back}
      destructive={!make}
      cancelBelow
      narrow
      busy={busy}
      disabled={wanted && !password}
      returnFocus={returnFocus}
      onClose={onClose}
      onConfirm={() => onConfirm(wanted ? password : undefined)}
    >
      {make ? (
        <>
          <p>{copy.role.can(passwords)}</p>
          <p>{copy.role.cannot}</p>
        </>
      ) : (
        <p>{copy.role.keeps(firstName(person))}</p>
      )}
      {wanted && (
        <OwnPassword
          id={id}
          value={password}
          busy={busy}
          refused={kind}
          onChange={(value) => {
            setPassword(value);
            onTyped();
          }}
        />
      )}
      {error && <Refusal id={`${id}-error`}>{error}</Refusal>}
    </ActionDialog>
  );
}
