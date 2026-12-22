import {
  useQuery,
  useQueryClient,
  type UseQueryOptions,
} from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { withDeadline } from "@/core/channels/hooks";
import { useBranding, useTelegram } from "@/core/features/hooks";

import {
  type AdminSummary,
  type BotList,
  getTelegramAdminSummary,
  listTelegramBots,
  switchTelegram,
} from "./api";
import { telegramPaused } from "./rows";
import type { TelegramReader } from "./text";

/** Every account's list starts with this, so one refresh reaches them all. */
export const telegramBotsQueryPrefix = ["telegram-bots"] as const;
const CLOCK_MS = 5000;

/**
 * The one list every place reads. It is read whenever the features answer is
 * known, also while Telegram cannot run, so a person still sees that the bots
 * are kept. The account is part of the key, so nothing crosses a sign-in.
 */
export function useTelegramBots({
  enabled = true,
  refetchInterval,
}: {
  enabled?: boolean;
  refetchInterval?: UseQueryOptions<BotList>["refetchInterval"];
} = {}) {
  const { user } = useAuth();
  const { known } = useTelegram(enabled);
  return useQuery({
    queryKey: [...telegramBotsQueryPrefix, user?.id ?? null],
    queryFn: listTelegramBots,
    enabled: enabled && known,
    refetchInterval,
  });
}

/** A row can change with time alone, when no answer changes and nothing re-renders. */
export function useTelegramClock(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), CLOCK_MS);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** Under the shared prefix, so a change to a bot refreshes the counts as well. */
export function telegramAdminQueryKey(account: string | null) {
  return [...telegramBotsQueryPrefix, account, "admin"] as const;
}

/** The installation's bots in numbers. Only an administrator may ask for them. */
export function useTelegramSummary() {
  const { user } = useAuth();
  const { known } = useTelegram();
  return useQuery({
    queryKey: telegramAdminQueryKey(user?.id ?? null),
    queryFn: () => withDeadline(getTelegramAdminSummary, 10_000),
    enabled: known && user?.system_role === "admin",
    retry: false,
  });
}

/** Resolves to whether the switch now stands where it was asked to. */
export function useSwitchTelegram() {
  const client = useQueryClient();
  const { user } = useAuth();
  const queryKey = telegramAdminQueryKey(user?.id ?? null);
  return async (next: boolean) => {
    let accepted = false;
    try {
      await withDeadline((signal) => switchTelegram(next, signal), 20_000);
      accepted = true;
    } catch {
      /* A lost answer can follow a stored change, so the read below decides. */
    }
    await client.cancelQueries({ queryKey });
    try {
      const answer = await client.fetchQuery({
        queryKey,
        queryFn: () => withDeadline(getTelegramAdminSummary, 10_000),
        retry: false,
        staleTime: 0,
      });
      accepted = (answer.switched_on ?? true) === next;
    } catch {
      if (accepted)
        client.setQueryData<AdminSummary>(
          queryKey,
          (old) => old && { ...old, switched_on: next },
        );
    }
    void client.invalidateQueries({ queryKey: ["features"] });
    void client.invalidateQueries({
      queryKey: [...telegramBotsQueryPrefix, user?.id ?? null],
      exact: true,
    });
    return accepted;
  };
}

export function useRefreshTelegramBots() {
  const queryClient = useQueryClient();
  return useCallback(
    () => queryClient.invalidateQueries({ queryKey: telegramBotsQueryPrefix }),
    [queryClient],
  );
}

/** Who reads a text that says whom to ask: no text sends a user to the provider. */
export function useTelegramReader(): TelegramReader {
  const { administrator, providerLabel } = useBranding();
  const paused = telegramPaused(useTelegram());
  return {
    admin: administrator,
    provider: providerLabel ?? "",
    ...(paused && { paused }),
  };
}
