import { useQuery, type QueryClient } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import type {
  Localized,
  ServiceChoice,
  ServiceChoices,
  ServiceMark,
} from "@/core/connections/types";

import { instanceBaseURL, request } from "./api";

export type NeededState =
  | "in-use"
  | "not-in-use"
  | "needs-reconnect"
  | "not-connected"
  /** Only an administrator reads these two; others are told whom to ask. */
  | "switched-off"
  | "set-up"
  | "ask-administrator"
  | "unavailable";

/** A service that a synth's job needs, as it stands for the person who asks. */
export interface NeededService extends ServiceMark {
  service_id: string;
  name: string;
  vendor: string;
  state: NeededState;
  /** Why it is unavailable, or why an account that is there needs a sign-in or a setup. */
  reason: string | null;
  account_label: string | null;
  choice: ServiceChoice | null;
  choices: ServiceChoices | null;
  limited: boolean;
  limit_note: Localized | null;
  provider_app: boolean;
}

export interface NeededServiceList {
  services: NeededService[];
}

/** What came of a sign-in that a synth's card began, until the card says it. */
export interface CardReturn {
  service: string;
  /** For a place other than the card, and for what the card cannot read by itself. */
  text: string;
  /** The account is there. How it stands with the synth, the card reads anew. */
  connected: boolean;
  /** Told before, by a card that a new one takes the place of. */
  again?: boolean;
}

export const cardReturnKey = (user: string | undefined, synth: string) =>
  ["service-card-return", user, synth] as const;

/** Leaves the line for the synth's card, and has it told by other means where no card takes it. */
export function tellCard(
  client: QueryClient,
  user: string,
  synth: string,
  line: CardReturn,
  otherwise: () => void,
  wait = 5000,
) {
  const key = cardReturnKey(user, synth);
  client.setQueryData<CardReturn>(key, line);
  setTimeout(() => {
    if (client.getQueryData(key) !== line) return;
    client.removeQueries({ queryKey: key, exact: true });
    otherwise();
  }, wait);
}

/**
 * What a person switched for a synth stands on its card and in the list of their
 * connections. Where both are on one page, the other of the two is read anew.
 */
export function readOnOtherList(
  client: QueryClient,
  synth: string,
  list: "needed-services" | "my-connections",
) {
  void client.invalidateQueries({
    predicate: ({ queryKey }) =>
      queryKey[0] === "agent-instances" &&
      queryKey.includes(synth) &&
      queryKey.includes(list),
  });
}

export function useNeededServices(synth: string, ids: readonly string[]) {
  const { user } = useAuth();
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    synth,
    "needed-services",
    ...ids,
  ] as const;
  const query = useQuery({
    queryKey: key,
    enabled: !!user && ids.length > 0,
    queryFn: ({ signal }) =>
      request<NeededServiceList>(
        instanceBaseURL(synth) +
          "/needed-services?" +
          new URLSearchParams(ids.map((id) => ["service", id])).toString(),
        { signal },
      ),
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: "always",
  });
  return { query, key };
}
