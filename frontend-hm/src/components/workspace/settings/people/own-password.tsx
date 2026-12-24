import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ActProblem } from "@/core/people/account-hooks";

import { usePeopleCopy } from "./copy";

/** What was wrong with one's own password; null where that was not it. */
export function useProofProblem(kind: ActProblem["kind"] | undefined) {
  const { copy, t, locale } = usePeopleCopy();
  switch (kind) {
    // The field that appears says it.
    case "own_password_required":
      return "";
    case "own_password_wrong":
      return copy.refused.ownPassword;
    case "too_many_tries":
      return t.login.tooManyTries.join(locale === "zh-CN" ? "" : " ");
    default:
      return null;
  }
}

/** One's own password, before an act that needs it. */
export function OwnPassword({
  id,
  value,
  busy,
  refused,
  onChange,
}: {
  /** What went wrong is said under `${id}-error`. */
  id: string;
  value: string;
  busy: boolean;
  refused: ActProblem["kind"] | undefined;
  onChange: (value: string) => void;
}) {
  const { copy, t } = usePeopleCopy();
  const field = useRef<HTMLInputElement>(null);
  const [show, setShow] = useState(false);
  const wrong = refused === "own_password_wrong";
  const again = wrong || refused === "own_password_required";
  useEffect(() => {
    if (again && !busy) field.current?.focus();
  }, [again, busy]);
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-semibold">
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
          value={value}
          readOnly={busy}
          aria-invalid={wrong || undefined}
          aria-describedby={wrong ? `${id}-error` : undefined}
          onChange={(event) => onChange(event.target.value)}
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
  );
}
