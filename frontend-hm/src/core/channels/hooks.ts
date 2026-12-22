import {
  type QueryClient,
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
import type { ChannelProviderId, ChannelRuntimeConfigValues } from "./types";

export const channelProviderQueryKey = ["channelProviders"] as const;
export const channelConnectionsQueryKey = ["channelConnections"] as const;

export function refreshChannelConnections(client: QueryClient) {
  void client.invalidateQueries({ queryKey: channelProviderQueryKey });
  void client.invalidateQueries({ queryKey: channelConnectionsQueryKey });
}

export function useChannelProviders() {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: channelProviderQueryKey,
    queryFn: () => withDeadline(listChannelProviders, 10000),
    retry: false,
  });
  return {
    enabled: data?.enabled ?? false,
    providers: data?.providers ?? [],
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

// The server may finish a DELETE even if the response was lost. Replace
// pre-shutdown reads and keep retry unavailable until both lists settle.
export async function reconcileChannels(client: QueryClient) {
  async function reload<T>(
    queryKey: readonly string[],
    read: (signal: AbortSignal) => Promise<T>,
  ) {
    await client.cancelQueries({ queryKey });
    await client.fetchQuery({
      queryKey,
      queryFn: () => withDeadline(read, 10_000),
      networkMode: "always",
      retry: false,
      staleTime: 0,
    });
  }
  await Promise.allSettled([
    reload(channelProviderQueryKey, listChannelProviders),
    reload(channelConnectionsQueryKey, listChannelConnections),
  ]);
}

/** Follows a change made elsewhere. A failed read leaves what is shown alone. */
export function useFollowDirectory(active: boolean, every = 5_000) {
  const client = useQueryClient();
  useEffect(() => {
    if (!active) return;
    let ended = false;
    let reading = false;
    const read = async () => {
      if (reading || document.hidden) return;
      reading = true;
      const before = client.getQueryState(channelProviderQueryKey);
      try {
        const answer = await withDeadline(listChannelProviders, 8_000);
        const now = client.getQueryState(channelProviderQueryKey);
        // An answer read since then, or one on its way, is the newer one.
        if (
          !ended &&
          now?.fetchStatus !== "fetching" &&
          now?.dataUpdatedAt === before?.dataUpdatedAt
        )
          client.setQueryData(channelProviderQueryKey, answer);
      } catch {
        /* The next turn asks again. */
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
