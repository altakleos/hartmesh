"use client";

import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";

export function usePersonNames(
  ids: readonly string[],
  inline = false,
): Map<string, string | null> {
  const { user } = useAuth();
  const { t } = useI18n();
  const people = usePeople(ids.filter((id) => !!id && id !== user?.id));
  return new Map(
    ids.map((id) => {
      if (id === user?.id)
        return [id, inline ? t.people.youInline : t.people.you];
      const result = people.get(id);
      if (!result || result.status === "loading") return [id, null];
      if (result.status === "error") return [id, t.people.unknown];
      if (!result.person) return [id, t.people.former];
      const trimmed = result.person.name?.trim();
      const name = trimmed?.length ? trimmed : result.person.email;
      return [id, result.person.active ? name : t.people.formerNamed(name)];
    }),
  );
}
export function usePersonName(id: string, inline = false): string | null {
  return usePersonNames([id], inline).get(id) ?? null;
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
