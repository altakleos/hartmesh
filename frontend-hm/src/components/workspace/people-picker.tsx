"use client";

import { Plus } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/core/auth/AuthProvider";
import { useFeatures } from "@/core/features";
import { selectPeopleSearch } from "@/core/features/api";
import { useI18n } from "@/core/i18n/hooks";
import { searchPeople, type Person } from "@/core/people/api";
import { isIMEComposing } from "@/lib/ime";

import { PersonIdentity } from "./person-identity";

interface PeoplePickerProps {
  onChange: (person: Person) => void;
  value?: Person | null;
  includeSelf?: boolean;
  existingIds?: readonly string[];
  selectedIds?: readonly string[];
  label?: string;
  disabled?: boolean;
  inputRef?: React.RefObject<HTMLInputElement | null>;
  invalidMessage?: string;
}

/** The draft and every search belong to one mounted account/authority scope. */
export function PeoplePicker(props: PeoplePickerProps) {
  const { user } = useAuth();
  return (
    <Picker
      key={`${user?.id}:${user?.system_role}:${user?.permissions?.join(",")}`}
      {...props}
    />
  );
}

function Picker({
  onChange,
  value,
  includeSelf = false,
  existingIds = [],
  selectedIds,
  label,
  disabled = false,
  inputRef,
  invalidMessage,
}: PeoplePickerProps) {
  const { user } = useAuth();
  const { t } = useI18n();
  const copy = t.agentInstances.access;
  const field = useRef<HTMLInputElement>(null);
  const editor = inputRef ?? field;
  const discovery = useFeatures(selectPeopleSearch);
  const mode = discovery.isError ? "exact" : (discovery.data ?? "exact");
  const exact = mode === "exact";
  const nameSearch = mode === "name_or_address";
  const hint = nameSearch
    ? copy.searchHintName
    : exact
      ? copy.searchHintFull
      : copy.searchHint;
  const id = useId();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(-1);
  const [answer, setAnswer] = useState<{
    scope: string;
    users: Person[];
    state: "loading" | "ready" | "error";
  }>();
  const current = useRef<AbortController | null>(null);
  const sequence = useRef(0);
  const text = query.trim();
  const length = Array.from(text).length;
  const valid = length >= 2 && length <= (exact ? 320 : 64);
  const scope = `${mode}\0${query}`;
  const result = answer?.scope === scope && !disabled ? answer : undefined;
  const busy = result?.state === "loading";

  const cancel = useCallback(() => {
    sequence.current += 1;
    current.current?.abort();
    current.current = null;
  }, []);

  const find = useCallback(async () => {
    if (!valid || disabled) return;
    cancel();
    const controller = new AbortController();
    current.current = controller;
    const captured = sequence.current;
    setActive(-1);
    setAnswer({ scope, state: "loading", users: [] });
    try {
      const { users } = await searchPeople(text, controller.signal, 20);
      if (!controller.signal.aborted && sequence.current === captured)
        setAnswer({ scope, state: "ready", users });
    } catch {
      if (!controller.signal.aborted && sequence.current === captured)
        setAnswer({ scope, state: "error", users: [] });
    }
  }, [valid, disabled, cancel, scope, text]);

  useEffect(() => {
    cancel();
    setActive(-1);
    const timer =
      !exact && valid && !disabled
        ? setTimeout(() => {
            void find();
          }, 300)
        : undefined;
    return () => {
      clearTimeout(timer);
      cancel();
    };
  }, [exact, mode, valid, disabled, find, cancel]);

  const self: Person | null =
    includeSelf && user
      ? {
          id: user.id,
          email: user.email,
          name: user.name ?? null,
          active: true,
        }
      : null;
  const options = [
    ...(self ? [self] : []),
    ...(result?.users ?? []).filter(
      (person) => person.active && person.id !== user?.id,
    ),
  ];
  function selectionStatus(person: Person) {
    if (existingIds.includes(person.id)) return t.synths.share.alreadyShared;
    if (selectedIds?.includes(person.id)) return t.synths.share.chosen;
    return null;
  }
  const enabledOptions = options
    .map((person, index) => (selectionStatus(person) ? -1 : index))
    .filter((index) => index >= 0);
  function select(index: number) {
    const person = options[index];
    if (!person || disabled || selectionStatus(person)) return;
    onChange(person);
    if (selectedIds) {
      cancel();
      setQuery("");
      setAnswer(undefined);
      setActive(-1);
      editor.current?.focus({ preventScroll: true });
    }
  }

  return (
    <div className="min-w-0 space-y-2 [overflow-wrap:anywhere]">
      <label htmlFor={id} className={selectedIds ? "font-semibold" : undefined}>
        {label ?? copy.add}
      </label>
      <p id={`${id}-hint`} className="text-muted-foreground text-sm">
        {hint}
      </p>
      <div className="flex gap-2">
        <Input
          ref={editor}
          id={id}
          role="combobox"
          type="text"
          inputMode={nameSearch ? "text" : "email"}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="md:text-base"
          aria-autocomplete="list"
          aria-controls={`${id}-results`}
          aria-expanded={options.length > 0}
          aria-activedescendant={
            active >= 0 && options[active]
              ? `${id}-option-${active}`
              : undefined
          }
          aria-invalid={invalidMessage ? true : undefined}
          aria-describedby={
            invalidMessage ? `${id}-hint ${id}-invalid` : `${id}-hint`
          }
          value={query}
          disabled={disabled}
          maxLength={exact ? 320 : 64}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (isIMEComposing(event)) return;
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              const index = enabledOptions.indexOf(active);
              const next =
                event.key === "ArrowDown"
                  ? index + 1
                  : index < 0
                    ? enabledOptions.length - 1
                    : index - 1;
              setActive(
                enabledOptions[
                  (next + enabledOptions.length) % enabledOptions.length
                ] ?? -1,
              );
            } else if (event.key === "Enter") {
              event.preventDefault();
              event.stopPropagation();
              if (active >= 0) select(active);
              else if (mode === "exact" && !busy) void find();
            }
          }}
        />
        {mode === "exact" && (
          <Button
            type="button"
            variant="outline"
            disabled={disabled || !valid || busy}
            onClick={() => void find()}
          >
            {copy.find}
          </Button>
        )}
      </div>
      {invalidMessage && (
        <p id={`${id}-invalid`} role="alert" className="text-bad text-sm">
          {invalidMessage}
        </p>
      )}
      {busy && <p role="status">{t.common.loading}</p>}
      {result?.state === "error" && <p role="alert">{copy.searchFailed}</p>}
      {result?.state === "ready" &&
        result.users.filter((person) => person.id !== user?.id && person.active)
          .length === 0 && (
          <p role="status">
            {exact
              ? copy.notFoundFull
              : nameSearch && !text.includes("@")
                ? copy.noNameMatch
                : copy.noResults}
          </p>
        )}
      <div
        id={`${id}-results`}
        role="listbox"
        aria-label={label ?? copy.add}
        className="space-y-1"
      >
        {options.map((person, index) => {
          const status = selectionStatus(person);
          const unavailable = disabled || status !== null;
          const isSelf = person.id === user?.id;
          return (
            <button
              type="button"
              id={`${id}-option-${index}`}
              key={person.id}
              role="option"
              aria-selected={
                active >= 0 ? active === index : value?.id === person.id
              }
              aria-disabled={unavailable}
              disabled={unavailable}
              tabIndex={-1}
              className="control-target hover:bg-muted aria-selected:bg-muted flex w-full min-w-0 items-center justify-between gap-2 rounded border p-2 text-left"
              onClick={() => select(index)}
            >
              {isSelf ? (
                <span>{t.people.you}</span>
              ) : (
                <PersonIdentity person={person} withInitials detail={status} />
              )}
              {!isSelf && !status && (
                <Plus aria-hidden="true" className="size-4 shrink-0" />
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
