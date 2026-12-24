"use client";

import {
  useId,
  useLayoutEffect,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";

import { FieldError } from "./brief-step";
import {
  CreationFailureNotice,
  isFinalRefusal,
  type CreationFailure,
} from "./creation-failure";
import { CreationProgress } from "./leave-creation";
import type { useSynthCreation } from "./use-synth-creation";
import { useSynthStartCopy } from "./use-synth-start-copy";

const NAME_LIMIT = 128;

export function fitsAsName(name: string) {
  const length = Array.from(name.trim()).length;
  return length > 0 && length <= NAME_LIMIT;
}

/** A page that makes a synth: its way back on top, and what it asks below. */
export function CreationFrame({
  back,
  children,
}: {
  back: ReactNode;
  children: ReactNode;
}) {
  return (
    <WorkspaceContainer className="h-full min-h-0">
      <WorkspaceHeader className="h-14" backLink={back} />
      <WorkspaceBody>{children}</WorkspaceBody>
    </WorkspaceContainer>
  );
}

/** The fields of a synth to be made, what became of the last press, and the two buttons that stay in view. */
export function CreationForm({
  creation: { submit, busy, busyRef, slow, failure, sentName },
  submitButton,
  onCancel,
  because,
  explained,
  children,
}: {
  creation: ReturnType<typeof useSynthCreation>;
  submitButton: RefObject<HTMLButtonElement | null>;
  onCancel: (opener: HTMLElement) => void;
  /** What the page itself knows to be in the way. */
  because: (failure: CreationFailure) => string | null;
  /** What the notice speaks of. It may be long, so it follows the notice, which stays in view. */
  explained?: ReactNode;
  children: ReactNode;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const { providerName, supportURL } = useBranding();
  const { keptOpen } = useSynthStartCopy();
  const outcome = useRef<HTMLDivElement>(null);
  const refusal = useRef<HTMLDivElement>(null);
  const progressId = useId();
  const administrator = user?.system_role === "admin";

  useLayoutEffect(() => {
    if (busy || failure)
      outcome.current?.scrollIntoView?.({ block: "nearest" });
    if (failure?.type === "refused" && isFinalRefusal(failure.error))
      refusal.current?.focus({ preventScroll: true });
  }, [busy, failure]);
  const explains = !!explained;
  useLayoutEffect(() => {
    if (explains) outcome.current?.scrollIntoView?.({ block: "start" });
  }, [explains]);

  return (
    <form
      className="flex h-full min-h-0 w-full flex-col"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="min-h-0 w-full flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[720px] space-y-5 px-4 pt-4 pb-6 sm:p-6">
          {children}
          <div ref={outcome}>
            {busy && (
              <CreationProgress id={progressId} name={sentName} slow={slow} />
            )}
            {failure && (
              <CreationFailureNotice
                failure={failure}
                name={sentName}
                providerName={administrator ? providerName : null}
                supportURL={administrator ? supportURL : null}
                pageNotice={refusal}
                because={because(failure)}
                kept={keptOpen}
              />
            )}
          </div>
          {explained}
        </div>
      </div>
      <div className="w-full shrink-0 border-t">
        <div className="grid auto-cols-fr grid-flow-col gap-2 px-4 py-2.5 sm:flex sm:justify-end sm:px-6">
          <Button
            type="button"
            variant="outline"
            className="h-auto min-w-0 whitespace-normal aria-disabled:opacity-50"
            aria-disabled={busy || undefined}
            aria-describedby={busy ? progressId : undefined}
            onClick={(event) => {
              if (!busyRef.current) onCancel(event.currentTarget);
            }}
          >
            {t.common.cancel}
          </Button>
          {/* A refusal does not last: a place may be free by the next press. */}
          <Button
            ref={submitButton}
            type="submit"
            className="h-auto min-w-0 whitespace-normal aria-disabled:opacity-50"
            aria-disabled={busy || undefined}
            aria-describedby={busy ? progressId : undefined}
          >
            {failure?.type === "unconfirmed"
              ? t.agentInstances.retry
              : t.synths.create.submit}
          </Button>
        </div>
      </div>
    </form>
  );
}

export function SynthNameField({
  value,
  onChange,
  field,
  submitted,
  placeholder,
  disabled,
}: {
  value: string;
  onChange: (value: string) => void;
  field: RefObject<HTMLInputElement | null>;
  /** The form was sent once: from then on a missing name is an error. */
  submitted: boolean;
  placeholder?: string;
  disabled: boolean;
}) {
  const { t } = useI18n();
  const id = useId();
  const missing = !value.trim();
  const error =
    fitsAsName(value) || (missing && !submitted)
      ? null
      : missing
        ? t.synths.create.nameRequired
        : t.agentInstances.create.nameInvalid;
  return (
    <div className="space-y-2">
      <label className="block font-semibold" htmlFor={id}>
        {t.synths.create.name}
      </label>
      <Input
        ref={field}
        id={id}
        className="control-target h-11 disabled:opacity-100"
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        aria-describedby={error ? `${id}-error` : undefined}
        aria-invalid={!!error}
        onChange={(event) => onChange(event.target.value)}
      />
      {error && <FieldError id={`${id}-error`}>{error}</FieldError>}
    </div>
  );
}
