"use client";

import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useAuth } from "@/core/auth/AuthProvider";

export function useSynthCreationPause() {
  const { user } = useAuth();
  const client = useQueryClient();
  const account = user?.id;
  const queryKey = ["synth-creation-pause", account];
  const { data: until = 0 } = useQuery<number>({
    queryKey,
    queryFn: skipToken,
  });
  useEffect(() => {
    if (!until) return;
    const timer = setTimeout(
      () => {
        const key = ["synth-creation-pause", account];
        client.setQueryData<number>(key, (current) =>
          current === until ? 0 : current,
        );
      },
      Math.max(0, until - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [account, client, until]);
  return {
    noRoom: until > Date.now(),
    markNoRoom: () => client.setQueryData(queryKey, Date.now() + 60_000),
  };
}
