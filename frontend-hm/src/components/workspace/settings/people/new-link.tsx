import { type RefObject, useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ActionDialog } from "@/components/workspace/connections/parts";
import type { useAccounts } from "@/core/people/account-hooks";
import { type Account, firstName, fullName } from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import { usePeopleCopy } from "./copy";

export type LinkActs = Pick<
  ReturnType<typeof useAccounts>,
  "busy" | "problem" | "forget" | "newLink"
>;

/** Why there is no new link for this person; empty while nothing is wrong. */
export function useLinkProblem(person: Account, { problem }: LinkActs) {
  const { copy, t, locale } = usePeopleCopy();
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
  switch (kind) {
    case "own_password_required":
      return "";
    case "own_password_wrong":
      return copy.refused.ownPassword;
    case "too_many_tries":
      return t.login.tooManyTries.join(locale === "zh-CN" ? "" : " ");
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
  const { copy, t } = usePeopleCopy();
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const error = useLinkProblem(person, acts);
  const { problem, busy } = acts;
  const required =
    problem?.act === "link" && problem.kind === "own_password_required";
  // The Gateway can want it though the list did not say so.
  const [wanted, setWanted] = useState(required);
  if (required && !wanted) setWanted(true);
  const withPassword = wanted || person.own_password;
  const wrong =
    problem?.act === "link" && problem.kind === "own_password_wrong";
  useEffect(() => {
    if ((wrong || required) && !busy) field.current?.focus();
  }, [wrong, required, busy]);
  const name = firstName(person);
  return (
    <ActionDialog
      title={copy.link.title(fullName(person))}
      confirm={copy.link.confirm}
      cancelBelow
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
          <div className="space-y-1.5">
            <label htmlFor={id} className="text-sm font-semibold">
              {copy.link.ownPassword}
            </label>
            <div className="flex flex-wrap items-start gap-2">
              <Input
                ref={field}
                id={id}
                data-first
                className="min-w-0 flex-[1_1_8rem]"
                type={show ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                readOnly={busy}
                aria-invalid={wrong || undefined}
                aria-describedby={wrong ? `${id}-error` : undefined}
                onChange={(event) => {
                  setPassword(event.target.value);
                  acts.forget();
                }}
              />
              <Button
                type="button"
                variant="outline"
                aria-controls={id}
                onClick={() => setShow(!show)}
              >
                {show ? t.login.hidePassword : t.login.showPassword}
              </Button>
            </div>
          </div>
        </>
      )}
      {error && (
        <p id={`${id}-error`} role="alert" className="text-bad">
          {error}
        </p>
      )}
    </ActionDialog>
  );
}
