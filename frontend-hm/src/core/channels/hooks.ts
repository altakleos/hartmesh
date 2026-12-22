import {
  type QueryClient,
  skipToken,
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { awaitAbortable } from "@/core/api/abort";

import {
  configureChannelProvider,
  connectChannelProvider,
  disconnectChannelConnection,
  disconnectChannelProvider,
  listChannelConnections,
  listChannelProviders,
} from "./api";
import { connectExpiresAt, startConnectionPoll } from "./connect-poll";
import type {
  ChannelConnection,
  ChannelProviderId,
  ChannelProvidersResponse,
  ChannelRuntimeConfigValues,
} from "./types";

export const channelProviderQueryKey = ["channelProviders"] as const;
export const channelConnectionsQueryKey = ["channelConnections"] as const;

export function refreshChannelConnections(client: QueryClient) {
  void client.invalidateQueries({ queryKey: channelProviderQueryKey });
  void client.invalidateQueries({ queryKey: channelConnectionsQueryKey });
}

export function useChannelProviders(enabled = true) {
  const { data, dataUpdatedAt, isLoading, error, refetch } = useQuery({
    enabled,
    queryKey: channelProviderQueryKey,
    queryFn: () => withDeadline(listChannelProviders, 10000),
    retry: false,
  });
  return {
    enabled: data?.enabled ?? false,
    providers: data?.providers ?? [],
    notSetUp: data?.not_set_up ?? false,
    dataUpdatedAt,
    refetch,
    isLoading,
    error,
  };
}

export function useChannelConnections(enabled = true) {
  const { data, isLoading, error } = useQuery({
    enabled,
    queryKey: channelConnectionsQueryKey,
    queryFn: () => withDeadline(listChannelConnections, 10000),
    retry: false,
  });
  return {
    connections: data ?? [],
    isLoading,
    error,
  };
}

export function useConnectChannelProvider() {
  const queryClient = useQueryClient();
  const active = useRef<Map<ChannelProviderId, AbortController> | null>(null);
  const [pending, setPending] = useState<ChannelProviderId[]>([]);

  useLayoutEffect(() => {
    const attempts = new Map<ChannelProviderId, AbortController>();
    active.current = attempts;
    return () => {
      active.current = null;
      attempts.forEach((controller) => controller.abort());
    };
  }, []);

  // The one-time code and deep link go directly to the caller.
  async function connect(
    provider: ChannelProviderId,
    onConnected: () => void,
    onExpired: () => void,
  ) {
    const attempts = active.current;
    if (!attempts) throw new DOMException("Connection cancelled", "AbortError");
    attempts.get(provider)?.abort();
    const controller = new AbortController();
    attempts.set(provider, controller);
    setPending((current) =>
      current.includes(provider) ? current : [...current, provider],
    );
    try {
      const result = await connectChannelProvider(provider, {
        signal: controller.signal,
      });
      controller.signal.throwIfAborted();
      if (result.provider !== provider)
        throw new Error("Unexpected channel provider");
      const refresh = () => refreshChannelConnections(queryClient);
      // A returning Telegram user can see actual accounts even if the
      // Gateway or the binding worker cannot confirm this individual receipt.
      window.addEventListener("focus", refresh);
      startConnectionPoll({
        provider,
        attemptId: result.attempt_id,
        expiresAt: connectExpiresAt(result.expires_in),
        signal: controller.signal,
        onConnected,
        onExpired,
        onFinish: () => {
          window.removeEventListener("focus", refresh);
          attempts.delete(provider);
          if (!controller.signal.aborted) refresh();
        },
      });
      return result;
    } catch (error) {
      controller.signal.throwIfAborted();
      attempts.delete(provider);
      throw error;
    } finally {
      if (!controller.signal.aborted)
        setPending((current) => current.filter((id) => id !== provider));
    }
  }
  return {
    connect,
    issuing: pending.length > 0,
    isPending: (provider: ChannelProviderId) => pending.includes(provider),
  };
}

export function useConfigureChannelProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      provider,
      values,
    }: {
      provider: ChannelProviderId;
      values: ChannelRuntimeConfigValues;
    }) => configureChannelProvider(provider, values),
    onSuccess: () => refreshChannelConnections(queryClient),
  });
}

export function useDisconnectChannelConnection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (connectionId: string) =>
      disconnectChannelConnection(connectionId),
    onSuccess: () => refreshChannelConnections(queryClient),
  });
}

export async function withDeadline<T>(
  request: (signal: AbortSignal) => Promise<T>,
  milliseconds: number,
) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), milliseconds);
  try {
    return await awaitAbortable(request(controller.signal), controller.signal);
  } finally {
    clearTimeout(timer);
  }
}

/** What the server answered after a change. A list it did not answer is absent. */
type Reread = {
  directory?: ChannelProvidersResponse;
  accounts?: ChannelConnection[];
};

// The server may finish a DELETE even if the response was lost. Replace
// pre-shutdown reads and keep retry unavailable until both lists settle.
async function reread(client: QueryClient): Promise<Reread> {
  async function reload<T>(
    queryKey: readonly string[],
    read: (signal: AbortSignal) => Promise<T>,
  ) {
    await client.cancelQueries({ queryKey });
    return client.fetchQuery({
      queryKey,
      queryFn: () => withDeadline(read, 10_000),
      networkMode: "always",
      retry: false,
      staleTime: 0,
    });
  }
  const [directory, accounts] = await Promise.allSettled([
    reload(channelProviderQueryKey, listChannelProviders),
    reload(channelConnectionsQueryKey, listChannelConnections),
  ]);
  return {
    directory: directory.status === "fulfilled" ? directory.value : undefined,
    accounts: accounts.status === "fulfilled" ? accounts.value : undefined,
  };
}

const turns = new WeakMap<
  QueryClient,
  { current: Promise<unknown>; next?: Promise<Reread> }
>();

/**
 * Reads both lists again and answers with what this read found. A cancelled
 * read would answer with the lists from before a change, so changes made close
 * together wait for the read under way and then share the one after it.
 */
export function reconcileChannels(client: QueryClient): Promise<Reread> {
  const turn = turns.get(client) ?? { current: Promise.resolve() };
  turns.set(client, turn);
  turn.next ??= turn.current.then(() => {
    turn.next = undefined;
    const read = reread(client);
    turn.current = read;
    return read;
  });
  return turn.next;
}

const channelSavesQueryKey = ["channelSaves"] as const;

/**
 * The apps whose keys are being saved, on whichever page: that a save is under
 * way, and nothing of what was typed.
 */
export function useSavingApps() {
  const client = useQueryClient();
  const { data: saves = {} } = useQuery<Record<string, boolean>>({
    queryKey: channelSavesQueryKey,
    queryFn: skipToken,
  });
  const set = (id: string, saving: boolean) =>
    client.setQueryData<Record<string, boolean>>(
      channelSavesQueryKey,
      (old) => ({ ...old, [id]: saving }),
    );
  return {
    isSaving: (id: string) => !!saves[id],
    begin: (id: string) => set(id, true),
    end: (id: string) => set(id, false),
  };
}

/** How long an app may take to sign in before it counts as stopped. */
const START_MS = 15_000;
const channelStartsQueryKey = ["channelStarts"] as const;

/** The apps this person switched on a moment ago, on whichever page. */
export function useStartingApps() {
  const client = useQueryClient();
  const { data: starts = {} } = useQuery<Record<string, number>>({
    queryKey: channelStartsQueryKey,
    queryFn: skipToken,
  });
  const update = (change: (old: Record<string, number>) => object) =>
    client.setQueryData<Record<string, number>>(
      channelStartsQueryKey,
      (old = {}) => ({ ...old, ...change(old) }),
    );
  return {
    isStarting: (id: string) => !!starts[id],
    /** Its time runs on when the page that switched it on is left. */
    begin: (id: string) => {
      const start = Date.now();
      update(() => ({ [id]: start }));
      setTimeout(
        () => update((old) => (old[id] === start ? { [id]: 0 } : {})),
        START_MS,
      );
    },
    end: (id: string) => update(() => ({ [id]: 0 })),
  };
}

export const FOLLOW_MS = 5_000;

/**
 * Follows a change made elsewhere. A failed read leaves what is shown alone;
 * the answer says when one failed last. Several places that follow at once
 * soon share one read, because a fresh answer makes the others wait a turn.
 */
export function useFollowDirectory(active: boolean, every = FOLLOW_MS) {
  const client = useQueryClient();
  const [failedAt, setFailedAt] = useState(0);
  useEffect(() => {
    if (!active) return;
    let ended = false;
    let reading = false;
    const read = async () => {
      if (reading || document.hidden) return;
      const before = client.getQueryState(channelProviderQueryKey);
      if (Date.now() - (before?.dataUpdatedAt ?? 0) < every / 2) return;
      reading = true;
      const started = Date.now();
      try {
        const answer = await withDeadline(listChannelProviders, 8_000);
        const now = client.getQueryState(channelProviderQueryKey);
        // An answer read since then, or one on its way, is the newer one.
        if (
          !ended &&
          now?.fetchStatus !== "fetching" &&
          now?.dataUpdatedAt === before?.dataUpdatedAt
        )
          // Its age counts from the question, or a slow one costs a turn.
          client.setQueryData(channelProviderQueryKey, answer, {
            updatedAt: started,
          });
      } catch {
        // The next turn asks again.
        if (!ended) setFailedAt(Date.now());
      } finally {
        reading = false;
      }
    };
    const timer = setInterval(() => void read(), every);
    return () => {
      ended = true;
      clearInterval(timer);
    };
  }, [active, client, every]);
  return failedAt;
}

export function useDisconnectChannelProvider(provider: ChannelProviderId) {
  const queryClient = useQueryClient();
  const mutationKey = ["disconnectChannelProvider", provider];
  const active = useIsMutating({ mutationKey });
  const mutation = useMutation({
    mutationKey,
    networkMode: "always",
    retry: false,
    mutationFn: () =>
      withDeadline(
        (signal) => disconnectChannelProvider(provider, signal),
        20_000,
      ),
    onSettled: () => reconcileChannels(queryClient),
  });
  return { ...mutation, isPending: mutation.isPending || active > 0 };
}
