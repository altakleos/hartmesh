"use client";

import { usePersonName } from "@/components/workspace/person-name";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

/** Who is in a conversation, the reader first; `ids` may name only some of them. */
export function PeopleLine({
  ids,
  count,
}: {
  ids: readonly string[];
  count: number;
}) {
  const { user } = useAuth();
  const { t } = useI18n();
  const first = ids.find((id) => id !== user?.id) ?? null;
  const person = usePersonName(first ?? "");
  return (
    <>
      {t.synths.conversations.people(
        first === null ? null : (person ?? "…"),
        count - 2,
      )}
    </>
  );
}
