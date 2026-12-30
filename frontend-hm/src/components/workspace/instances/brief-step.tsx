"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, TriangleAlert } from "lucide-react";
import { useId, useRef, useState, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  listInstanceRoles,
  type InstanceRole,
} from "@/core/agent-instances/api";
import type { Sharing } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export const MAX_BRIEF = 65_536;

export interface BriefDraft {
  name: string;
  sharing: Sharing | null;
  brief: string;
  /** The text this form itself last put into the brief field. */
  placed: string;
  role: InstanceRole | null;
}

export const EMPTY_DRAFT: BriefDraft = {
  name: "",
  sharing: null,
  brief: "",
  placed: "",
  role: null,
};

/** The person wrote something of their own; the form leaves it alone. */
function changed(draft: BriefDraft) {
  return draft.brief !== draft.placed && draft.brief !== "";
}

/** What the form itself puts into the field for a choice and a role. */
function starting(
  sharing: Sharing | null,
  role: InstanceRole | null,
  suggestion: string,
) {
  return [sharing === "shared" ? suggestion : "", role?.soul ?? ""]
    .filter(Boolean)
    .join("\n\n");
}

export function BriefStep({
  value,
  onChange,
  disabled = false,
  submitted,
  nameField,
  firstChoice,
  briefField,
}: {
  value: BriefDraft;
  onChange: (value: BriefDraft) => void;
  disabled?: boolean;
  submitted: boolean;
  nameField: RefObject<HTMLInputElement | null>;
  firstChoice: RefObject<HTMLInputElement | null>;
  briefField: RefObject<HTMLTextAreaElement | null>;
}) {
  const { user } = useAuth();
  const feature = useAgentInstances();
  const { t } = useI18n();
  const copy = t.synths.create;
  const roleCopy = t.agentInstances.create;
  const id = useId();
  const enabled = feature.known && feature.enabled && !!user;
  const roles = useQuery({
    queryKey: [
      "agent-instance-roles",
      user?.id,
      user?.system_role,
      user?.permissions,
    ],
    queryFn: ({ signal }) => listInstanceRoles(signal),
    enabled,
    retry: false,
  });
  const [replacement, setReplacement] = useState<{
    role: InstanceRole | null;
  }>();
  const [examples, setExamples] = useState(false);
  const exampleButton = useRef<HTMLButtonElement>(null);
  const keepBrief = useRef<HTMLButtonElement>(null);
  const name = value.name.trim();
  const nameError =
    Array.from(name).length > 128
      ? roleCopy.nameInvalid
      : submitted && !name
        ? copy.nameRequired
        : null;
  const choiceError = submitted && !value.sharing;
  const tooLong = Array.from(value.brief).length > MAX_BRIEF;
  const showExamples = !roles.isSuccess || roles.data.roles.length > 0;

  function choose(sharing: Sharing) {
    if (disabled) return;
    const keep = changed(value);
    // A role's text the person emptied does not come back with the choice.
    const role = value.brief === "" ? null : value.role;
    const placed = starting(sharing, role, copy.briefSuggestion);
    onChange({
      ...value,
      sharing,
      ...(keep ? {} : { brief: placed, placed }),
    });
  }
  function apply(role: InstanceRole | null, keep: boolean) {
    if (disabled) return;
    const placed = starting(value.sharing, role, copy.briefSuggestion);
    onChange({
      ...value,
      role,
      name: name ? value.name : (role?.name ?? ""),
      ...(keep ? {} : { brief: placed, placed }),
    });
    setReplacement(undefined);
  }
  function select(role: InstanceRole | null) {
    setExamples(false);
    if (
      changed(value) &&
      value.brief !== starting(value.sharing, role, copy.briefSuggestion)
    )
      setReplacement({ role });
    else apply(role, false);
  }

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <label className="block text-sm font-semibold" htmlFor={`${id}-name`}>
          {copy.name}
        </label>
        <Input
          ref={nameField}
          id={`${id}-name`}
          className="control-target h-11 disabled:opacity-100"
          value={value.name}
          disabled={disabled}
          placeholder={copy.namePlaceholder}
          aria-describedby={`${id}-name-help${nameError ? ` ${id}-name-error` : ""}`}
          aria-invalid={!!nameError}
          onChange={(event) => onChange({ ...value, name: event.target.value })}
        />
        {nameError && (
          <FieldError id={`${id}-name-error`}>{nameError}</FieldError>
        )}
        <p
          id={`${id}-name-help`}
          className="text-muted-foreground text-[13px] leading-5"
        >
          {copy.nameHelp}
        </p>
      </div>
      <fieldset
        className="min-w-0 space-y-2"
        aria-describedby={`${id}-permanent${choiceError ? ` ${id}-choice-error` : ""}`}
        aria-invalid={choiceError}
        disabled={disabled}
      >
        <legend className="text-sm font-semibold">{copy.sharing.label}</legend>
        <p
          id={`${id}-permanent`}
          className="text-muted-foreground text-[13px] leading-5"
        >
          {copy.sharing.permanent}
        </p>
        {(["private", "shared"] as const).map((sharing) => (
          <label
            data-theme-part="card"
            key={sharing}
            className={cn(
              "bg-card flex min-w-0 items-start gap-3 rounded-xl border p-3",
              choiceError
                ? "border-destructive"
                : "border-input has-checked:border-primary",
            )}
          >
            <input
              ref={sharing === "private" ? firstChoice : undefined}
              type="radio"
              className="shrink-0"
              name={`${id}-sharing`}
              aria-labelledby={`${id}-${sharing}-label`}
              aria-describedby={`${id}-${sharing}${choiceError ? ` ${id}-choice-error` : ""}`}
              checked={value.sharing === sharing}
              onChange={() => choose(sharing)}
            />
            <span className="min-w-0">
              <span
                id={`${id}-${sharing}-label`}
                className="block text-sm font-semibold"
              >
                {copy.sharing[sharing].label}
              </span>
              <span
                id={`${id}-${sharing}`}
                className="text-muted-foreground text-[13px] leading-5"
              >
                {copy.sharing[sharing].help}
              </span>
            </span>
          </label>
        ))}
        {choiceError && (
          <FieldError id={`${id}-choice-error`}>
            {copy.sharingRequired}
          </FieldError>
        )}
      </fieldset>
      <div className="space-y-2">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <label className="font-semibold" htmlFor={`${id}-brief`}>
            {copy.brief}
          </label>
          <span className="text-muted-foreground text-[13px] leading-5">
            {copy.briefOptional}
          </span>
        </div>
        <p
          id={`${id}-brief-purpose`}
          className="text-muted-foreground text-[13px] leading-5"
        >
          {copy.briefPurpose}
        </p>
        {showExamples && (
          <Button
            ref={exampleButton}
            type="button"
            variant="outline"
            className="h-auto max-w-full justify-start text-left wrap-anywhere whitespace-normal"
            disabled={disabled}
            onClick={() => setExamples(true)}
          >
            <span className="min-w-0">
              {value.role ? copy.exampleNamed(value.role.name) : copy.examples}
            </span>
            <ChevronDown aria-hidden />
          </Button>
        )}
        <Textarea
          ref={briefField}
          id={`${id}-brief`}
          rows={6}
          className="field-sizing-fixed min-h-40 resize-y disabled:opacity-100"
          value={value.brief}
          disabled={disabled}
          placeholder={roleCopy.briefPlaceholder}
          aria-describedby={`${id}-brief-purpose ${id}-brief-help${tooLong ? ` ${id}-brief-error` : ""}`}
          aria-invalid={tooLong}
          onChange={(event) =>
            onChange({ ...value, brief: event.target.value })
          }
        />
        {tooLong && (
          <FieldError id={`${id}-brief-error`}>
            {roleCopy.briefTooLong}
          </FieldError>
        )}
        <div
          id={`${id}-brief-help`}
          className="text-muted-foreground space-y-2 text-[13px] leading-5"
        >
          <p>{copy.briefHelp}</p>
          {value.sharing === "shared" && <p>{copy.briefSuggestionHelp}</p>}
        </div>
      </div>
      <Dialog open={examples && !disabled} onOpenChange={setExamples}>
        <DialogContent
          className="gap-3"
          returnFocus={exampleButton}
          onCloseAutoFocus={(event) => {
            if (replacement) event.preventDefault();
          }}
        >
          <DialogHeader className="border-b pb-3">
            <DialogTitle>{copy.examples}</DialogTitle>
          </DialogHeader>
          <DialogDescription>{copy.examplesHelp}</DialogDescription>
          {roles.isFetching && <p role="status">{t.common.loading}</p>}
          {roles.isError && !roles.isFetching && (
            <div className="bg-bad-bg space-y-2 rounded-xl p-3" role="alert">
              <p>{roleCopy.rolesFailed}</p>
              <Button
                type="button"
                variant="outline"
                onClick={() => void roles.refetch()}
              >
                {t.agentInstances.retry}
              </Button>
            </div>
          )}
          <div className="grid gap-1">
            {(roles.isError ? [] : (roles.data?.roles ?? [])).map((role) => (
              <ExampleRow
                key={role.id}
                name={role.name}
                description={role.description}
                current={value.role?.id === role.id}
                onClick={() => select(role)}
              />
            ))}
            <ExampleRow
              name={roleCopy.roleBlank}
              description={roleCopy.roleBlankDescription}
              current={value.role === null}
              onClick={() => select(null)}
            />
          </div>
        </DialogContent>
      </Dialog>
      <Dialog
        open={!!replacement && !disabled}
        onOpenChange={(open) => {
          if (!open) setReplacement(undefined);
        }}
      >
        <DialogContent
          returnFocus={exampleButton}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            keepBrief.current?.focus({ preventScroll: true });
          }}
        >
          <DialogHeader className="border-b pb-3">
            <DialogTitle className="wrap-anywhere">
              {roleCopy.replaceBrief}
            </DialogTitle>
          </DialogHeader>
          <DialogDescription>{copy.replaceHelp}</DialogDescription>
          <DialogFooter className="grid grid-cols-1 border-t pt-3 md:flex [&>button]:h-auto [&>button]:max-w-full [&>button]:wrap-anywhere [&>button]:whitespace-normal">
            <Button
              ref={keepBrief}
              type="button"
              variant="outline"
              onClick={() => replacement && apply(replacement.role, true)}
            >
              {roleCopy.keepBrief}
            </Button>
            <Button
              type="button"
              onClick={() => replacement && apply(replacement.role, false)}
            >
              {roleCopy.useRoleBrief}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export function FieldError({ id, children }: { id: string; children: string }) {
  return (
    <p id={id} className="text-bad flex items-start gap-2 text-sm" role="alert">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      {children}
    </p>
  );
}

function ExampleRow({
  name,
  description,
  current,
  onClick,
}: {
  name: string;
  description: string;
  current: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="control-target hover:bg-muted flex min-w-0 items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left wrap-anywhere"
      aria-current={current || undefined}
      onClick={onClick}
    >
      <span className="min-w-0">
        <span className="block text-sm font-semibold">{name}</span>
        <span className="text-muted-foreground text-[13px] leading-5">
          {description}
        </span>
      </span>
      {current && (
        <Check className="text-primary size-4 shrink-0" aria-hidden />
      )}
    </button>
  );
}
