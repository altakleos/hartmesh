/**
 * Recipients of messages for the picker, loaded from the server. Absent values
 * are displayed as gaps. Reference: `backend/docs/WHERE_TEXT_GOES.md`.
 */
import { useQuery } from "@tanstack/react-query";

import { throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import type { ChatOptionsTranslations } from "@/core/i18n/locales/chat-options-en";

export interface TextCompany {
  /** A kind this page doesn't know counts by its name alone. */
  kind: string;
  name: string | null;
  is_your_provider?: boolean;
  gets_text?: boolean;
}

export interface WhereTextGoes {
  companies: TextCompany[];
}

async function load(language: string, signal?: AbortSignal) {
  const response = await fetch(
    `${getBackendBaseURL()}/api/where-text-goes?language=${encodeURIComponent(language)}`,
    { signal },
  );
  if (!response.ok)
    await throwGatewayApiError(
      response,
      `Where the text goes answered ${response.status}`,
    );
  return (await response.json()) as WhereTextGoes;
}

/** Read again each time a screen that shows it opens: a switch or a key changes it at once. */
export function useWhereTextGoes(language: string) {
  return useQuery({
    queryKey: ["where-text-goes", language],
    queryFn: ({ signal }) => load(language, signal),
    staleTime: 0,
    retry: 1,
  });
}

const AT_MOST = 6;
const THEN_SHOWN = 5;

/** One sentence for whichever model is chosen: another one can step in. */
export function companiesSentence(
  { companies }: WhereTextGoes,
  copy: ChatOptionsTranslations,
): string {
  const getting = companies.filter((company) => company.gets_text !== false);
  const named = getting.map((company) =>
    company.is_your_provider && !company.name
      ? copy.yourProvider
      : company.kind === "address" && !company.name
        ? copy.addedAddress
        : company.name,
  );
  // A company reached in two ways stands in the answer twice.
  const names = [...new Set(named.filter((name) => name !== null))];
  const others = named.includes(null);
  if (names.length === 0) return copy.goesNobodyKnows;
  if (names.length === 1 && !others) return copy.goesToOne(names[0]!);
  const shown = names.length > AT_MOST ? names.slice(0, THEN_SHOWN) : names;
  return copy.canGoTo(copy.names(shown, names.length - shown.length), others);
}
