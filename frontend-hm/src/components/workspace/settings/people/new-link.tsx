import { type RefObject, useId, useState } from "react";

import { ActionDialog } from "@/components/workspace/connections/parts";
import type { useAccounts } from "@/core/people/account-hooks";
import { type Account, firstName, fullName } from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import { usePeopleCopy } from "./copy";
import { OwnPassword, useProofProblem } from "./own-password";
import { Refusal } from "./refusal";

export type LinkActs = Pick<
  ReturnType<typeof useAccounts>,
  "busy" | "problem" | "forget" | "newLink"
>;

/** Why there is no new link for this person; empty while nothing is wrong. */
export function useLinkProblem(person: Account, { problem }: LinkActs) {
  const { copy } = usePeopleCopy();
  const proof = useProofProblem(problem?.kind);
  if (
    problem?.act !== "link" ||
    problem.id !== person.id ||
    problem.state !== person.state
  )
    return "";
  const { kind } = problem;
  // It came late: the list has a link that was not there.
  if (kind === "unsaved" || kind === "unread")
    if (problem.linkAt !== (person.link?.at ?? null)) return "";
  if (proof !== null) return proof;
  switch (kind) {
    case "wrong_date":
      return copy.refused.date;
    case "unseen":
      return copy.refused.unseen;
    case "unsaved":
      return copy.refused.unsaved;
    case "unread":
      return copy.failed;
    default:
      return copy.refused.link;
  }
}

/** Whether pressing "New link" makes one, or something has to be asked. */
export const needsNoQuestion = (person: Account) =>
  !!person.link && !person.own_password;

/** Before a password that works is taken, and for one's own password. */
export function NewLinkQuestion({
  person,
  acts,
  returnFocus,
  onClose,
  onMade,
}: {
  person: Account;
  acts: LinkActs;
  returnFocus: RefObject<HTMLElement | null>;
  onClose: () => void;
  onMade: (link: MadeLink) => void;
}) {
  const { copy } = usePeopleCopy();
  const id = useId();
  const [password, setPassword] = useState("");
  const error = useLinkProblem(person, acts);
  const { problem, busy } = acts;
  const refused = problem?.act === "link" ? problem.kind : undefined;
  const required = refused === "own_password_required";
  // The Gateway can want it though the list did not say so.
  const [wanted, setWanted] = useState(required);
  if (required && !wanted) setWanted(true);
  const withPassword = wanted || person.own_password;
  const name = firstName(person);
  return (
    <ActionDialog
      title={copy.link.title(fullName(person))}
      confirm={copy.link.confirm}
      cancelBelow
      narrow
      busy={busy}
      disabled={withPassword && !password}
      returnFocus={returnFocus}
      onClose={() => {
        acts.forget();
        onClose();
      }}
      onConfirm={() =>
        void acts
          .newLink(person, withPassword ? password : undefined)
          .then((link) => link && onMade(link))
      }
    >
      {!person.link && <p>{copy.link.explains(name)}</p>}
      {withPassword && (
        <>
          <p>{copy.link.administrator(name)}</p>
          <OwnPassword
            id={id}
            value={password}
            busy={busy}
            refused={refused}
            onChange={(value) => {
              setPassword(value);
              acts.forget();
            }}
          />
        </>
      )}
      {error && <Refusal id={`${id}-error`}>{error}</Refusal>}
    </ActionDialog>
  );
}
