import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { type Outcome, saveOwnName } from "@/core/people/accounts";

import { ChangeName } from "./people/change-name";
import { usePeopleCopy } from "./people/copy";

/**
 * Lets the signed-in person set or clear the name they are shown by. Not for a
 * company account, whose sign-in sends the name every time.
 */
export function OwnName({ user }: { user: User }) {
  const { applyUser, refreshUser } = useAuth();
  const client = useQueryClient();
  const { copy } = usePeopleCopy();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Exclude<
    Outcome,
    { kind: "done" }
  > | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  // A press nobody knows the end of keeps its id, so that it is done once.
  const lost = useRef<{ name: string | null; actId: string }>(null);
  const name = user.name?.trim() ? user.name : null;

  async function save(typed: string | null) {
    if (busy) return;
    const actId =
      lost.current?.name === typed ? lost.current.actId : crypto.randomUUID();
    setBusy(true);
    setProblem(null);
    const outcome = await saveOwnName(typed, actId);
    lost.current =
      outcome.kind === "done" || outcome.kind === "refused"
        ? null
        : { name: typed, actId };
    setBusy(false);
    if (outcome.kind === "done") {
      // Every screen reads the own name from here.
      applyUser({ ...user, name: outcome.name });
      setOpen(false);
      void client.invalidateQueries({ queryKey: ["accounts"] });
      return;
    }
    setProblem(outcome);
    // It may have been carried out all the same, or the account has changed.
    void refreshUser();
  }

  const refused =
    problem?.kind === "refused" && problem.code === "not_understood";
  // Where nobody answered, Details speaks of its list; there is none here.
  const error = !problem
    ? ""
    : problem.kind === "unsaved"
      ? copy.refused.unsaved
      : refused
        ? copy.refused.nameIsAddress
        : copy.refused.name;

  return (
    <>
      <button
        ref={button}
        type="button"
        className="control-target text-primary text-left text-sm font-medium underline underline-offset-2"
        onClick={() => {
          setProblem(null);
          setOpen(true);
        }}
      >
        {name ? copy.name.change : copy.name.add}
      </button>
      {open && (
        <ChangeName
          person={{ name, email: user.email }}
          busy={busy}
          error={error}
          refused={refused}
          returnFocus={button}
          onTyped={() => setProblem(null)}
          onClose={() => setOpen(false)}
          onSave={(typed) => void save(typed)}
        />
      )}
    </>
  );
}
