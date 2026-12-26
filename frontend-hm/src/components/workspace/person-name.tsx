"use client";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { sentenceSubject } from "@/core/i18n/sentence-subject";
import { usePeople } from "@/core/people/hooks";

class PersonNames extends Map<string, string | null> {
  private readonly subjects = new Map<string, string>();
  private readonly bare = new Map<string, string>();

  standIn(id: string, label: string) {
    this.set(id, label);
    this.subjects.set(id, sentenceSubject(null, label));
  }

  former(id: string, name: string, marked: string) {
    this.set(id, marked);
    this.bare.set(id, name);
  }

  /** `bare` begins a sentence that says itself that the account is off. */
  override get(id: string, position?: "sentence" | "bare") {
    if (position === "bare" && this.bare.has(id)) return this.bare.get(id);
    if (position && this.subjects.has(id)) return this.subjects.get(id);
    return super.get(id);
  }
}

export function usePersonNames(ids: readonly string[], inline = false) {
  const { user } = useAuth();
  const { t } = useI18n();
  const people = usePeople(ids.filter((id) => !!id && id !== user?.id));
  const names = new PersonNames();
  for (const id of ids) {
    const result = people.get(id);
    if (id === user?.id)
      names.standIn(id, inline ? t.people.youInline : t.people.you);
    else if (!result || result.status === "loading") names.set(id, null);
    else if (result.status === "error") names.standIn(id, t.people.unknown);
    else if (!result.person) names.standIn(id, t.people.former);
    else {
      const trimmed = result.person.name?.trim();
      const name = trimmed?.length ? trimmed : result.person.email;
      if (result.person.active) names.set(id, name);
      else names.former(id, name, t.people.formerNamed(name));
    }
  }
  return names;
}
export function usePersonName(
  id: string,
  inline: boolean | "sentence" = false,
): string | null {
  const names = usePersonNames([id], inline === true);
  return names.get(id, inline === "sentence" ? "sentence" : undefined) ?? null;
}

export function PersonName({
  id,
  inline = false,
  format,
}: {
  id: string;
  inline?: boolean;
  format?: (name: string) => string;
}) {
  const name = usePersonName(id, inline);
  return (
    <span aria-busy={name === null} className="[overflow-wrap:anywhere]">
      {format ? format(name ?? "…") : (name ?? "…")}
    </span>
  );
}
