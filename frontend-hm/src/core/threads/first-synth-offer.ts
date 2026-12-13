"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { getCsrfHeaders } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

export function useFirstSynthOffer(
  userId: string | undefined,
  threadId: string,
  eligible: boolean,
) {
  const client = useQueryClient();
  const url = `${getBackendBaseURL()}/api/v1/auth/preferences`;
  const key = ["first-synth-offer", userId, threadId] as const;
  const scope = JSON.stringify([userId, threadId]);
  const submitted = useRef<string | null>(null);
  const [answeredHere, setAnsweredHere] = useState<string | null>(null);
  const answer = useQuery({
    queryKey: key,
    enabled: eligible && !!userId && answeredHere !== scope,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryFn: async ({ signal }) => {
      if (!userId) return null;
      const response = await fetch(url, {
        credentials: "include",
        headers: { "X-Expected-User-Id": userId },
        signal,
      });
      if (!response.ok) return null;
      const preferences = (await response.json()) as {
        first_synth_offer_answered?: boolean | null;
      };
      // A gateway without this field cannot preserve the choice.
      return preferences.first_synth_offer_answered === null
        ? false
        : (preferences.first_synth_offer_answered ?? null);
    },
  });
  const visible =
    eligible &&
    !!userId &&
    answeredHere !== scope &&
    answer.isSuccess &&
    !answer.isFetching &&
    answer.data === false;

  function rememberAnswer(): boolean {
    if (!userId || !visible || submitted.current === scope) return false;
    submitted.current = scope;
    setAnsweredHere(scope);
    void fetch(url, {
      method: "PATCH",
      credentials: "include",
      headers: {
        "X-Expected-User-Id": userId,
        "Content-Type": "application/json",
        ...getCsrfHeaders(),
      },
      body: JSON.stringify({ first_synth_offer_answered: true }),
    })
      .then((response) => {
        if (response.ok) client.setQueryData(key, true);
      })
      .catch(() => undefined);
    return true;
  }

  return { visible, rememberAnswer };
}
