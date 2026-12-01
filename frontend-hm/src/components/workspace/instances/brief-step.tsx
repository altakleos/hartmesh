"use client";

import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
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
}: {
  value: BriefDraft;
  onChange: (value: BriefDraft) => void;
  disabled?: boolean;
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
  const [nameTouched, setNameTouched] = useState(false);
  const name = value.name.trim();
  const nameInvalid =
    Array.from(name).length < 1 || Array.from(name).length > 128;
  const tooLong = Array.from(value.brief).length > MAX_BRIEF;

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
    if (
      changed(value) &&
      value.brief !== starting(value.sharing, role, copy.briefSuggestion)
    )
      setReplacement({ role });
    else apply(role, false);
  }

  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <label htmlFor={`${id}-name`}>{copy.name}</label>
        <Input
          id={`${id}-name`}
          value={value.name}
          disabled={disabled}
          placeholder={copy.namePlaceholder}
          aria-describedby={`${id}-name-help${nameTouched && nameInvalid ? ` ${id}-name-error` : ""}`}
          aria-invalid={nameTouched && nameInvalid}
          onChange={(event) => {
            setNameTouched(true);
            onChange({ ...value, name: event.target.value });
          }}
        />
        <p id={`${id}-name-help`} className="text-muted-foreground text-sm">
          {copy.nameHelp}
        </p>
        {nameTouched && nameInvalid && (
          <p id={`${id}-name-error`} role="alert">
            {roleCopy.nameInvalid}
          </p>
        )}
      </div>
      <fieldset
        className="space-y-2"
        aria-describedby={`${id}-permanent`}
        disabled={disabled}
      >
        <legend>{copy.sharing.label}</legend>
        {(["private", "shared"] as const).map((sharing) => (
          <label
            key={sharing}
            className="has-checked:bg-muted flex items-start gap-3 rounded-md border p-3"
          >
            <input
              type="radio"
              className="mt-1"
              name={`${id}-sharing`}
              aria-describedby={`${id}-${sharing}`}
              checked={value.sharing === sharing}
              onChange={() => choose(sharing)}
            />
            <span>
              <span className="block font-medium">
                {copy.sharing[sharing].label}
              </span>
              <span
                id={`${id}-${sharing}`}
                className="text-muted-foreground text-sm"
              >
                {copy.sharing[sharing].help}
              </span>
            </span>
          </label>
        ))}
        <p id={`${id}-permanent`} className="text-sm">
          {copy.sharing.permanent}
        </p>
      </fieldset>
      <div className="space-y-2">
        <h3 className="font-medium">
          {name ? roleCopy.roleHeading(name) : roleCopy.roleHeadingUnnamed}
        </h3>
        {roles.isFetching && <p role="status">{t.common.loading}</p>}
        {roles.isError && (
          <div role="alert">
            <p>{roleCopy.rolesFailed}</p>
            <Button
              type="button"
              variant="outline"
              disabled={disabled || roles.isFetching}
              onClick={() => void roles.refetch()}
            >
              {t.agentInstances.retry}
            </Button>
          </div>
        )}
        {roles.isSuccess && !roles.data.roles.length && (
          <p>{roleCopy.rolesNone}</p>
        )}
        <div className="grid gap-2 sm:grid-cols-2">
          {(roles.isError ? [] : (roles.data?.roles ?? [])).map((role) => (
            <button
              type="button"
              className="hover:bg-muted aria-pressed:bg-muted rounded-md border p-3 text-left disabled:opacity-50"
              key={role.id}
              aria-pressed={value.role?.id === role.id}
              disabled={disabled}
              onClick={() => select(role)}
            >
              <span className="block font-medium">{role.name}</span>
              <span className="text-muted-foreground text-sm">
                {role.description}
              </span>
            </button>
          ))}
          <button
            type="button"
            className="hover:bg-muted aria-pressed:bg-muted rounded-md border p-3 text-left disabled:opacity-50"
            aria-pressed={value.role === null}
            disabled={disabled}
            onClick={() => select(null)}
          >
            <span className="block font-medium">{roleCopy.roleBlank}</span>
            <span className="text-muted-foreground text-sm">
              {roleCopy.roleBlankDescription}
            </span>
          </button>
        </div>
      </div>
      <div className="space-y-2">
        <label htmlFor={`${id}-brief`}>{copy.brief}</label>
        <Textarea
          id={`${id}-brief`}
          className="min-h-36"
          value={value.brief}
          disabled={disabled}
          placeholder={roleCopy.briefPlaceholder}
          aria-describedby={`${id}-brief-help${tooLong ? ` ${id}-brief-error` : ""}`}
          aria-invalid={tooLong}
          onChange={(event) =>
            onChange({ ...value, brief: event.target.value })
          }
        />
        <div
          id={`${id}-brief-help`}
          className="text-muted-foreground space-y-2 text-sm"
        >
          <p>{copy.briefHelp(name)}</p>
          {value.sharing === "shared" && <p>{copy.briefSuggestionHelp}</p>}
        </div>
        {tooLong && (
          <p id={`${id}-brief-error`} role="alert">
            {roleCopy.briefTooLong}
          </p>
        )}
      </div>
      <Dialog
        open={!!replacement && !disabled}
        onOpenChange={(open) => {
          if (!open) setReplacement(undefined);
        }}
      >
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>{roleCopy.replaceBrief}</DialogTitle>
          <DialogFooter>
            <Button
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
