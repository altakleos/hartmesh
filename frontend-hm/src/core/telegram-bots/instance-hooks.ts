"use client";

import {
  useQueries,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import { InstanceApiError } from "@/core/agent-instances/api";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  getSynth,
  type SynthDetail,
  type SynthView,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useTelegram } from "@/core/features/hooks";

import { getTelegramPolicy } from "./api";
import { telegramBotsQueryPrefix } from "./hooks";
import { InstanceReadPool, readTelegramInstances } from "./instance-reads";

const pools = new WeakMap<QueryClient, InstanceReadPool>();
function poolOf(client: QueryClient) {
  let pool = pools.get(client);
  if (!pool) {
    pool = new InstanceReadPool();
    pools.set(client, pool);
  }
  return pool;
}

/** The list is complete before a missing instance is interpreted as lost access. */
export function useTelegramInstanceDiscovery() {
  const { user } = useAuth();
  const telegram = useTelegram();
  const feature = useAgentInstances();
  const enabled =
    !!user &&
    telegram.known &&
    feature.known &&
    feature.enabled &&
    hasCeiling(user.permissions, "agents:read");
  const query = useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "telegram-discovery",
    ],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      readTelegramInstances(signal),
    enabled,
    retry: false,
    refetchInterval: 10_000,
  });
  const complete = enabled && query.isSuccess;
  return {
    feature,
    retry: () => query.refetch(),
    complete,
    pending: enabled && query.isPending,
    error: enabled && query.isError,
    instances: complete ? query.data : [],
  };
}

type DetailKey = Pick<SynthView, "id"> &
  Partial<Pick<SynthView, "generation" | "access">>;
function detailOptions(
  client: QueryClient,
  user: ReturnType<typeof useAuth>["user"],
  instance?: DetailKey,
) {
  return {
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      instance?.id,
      "telegram-detail",
      instance?.generation,
      instance?.access,
    ],
    enabled:
      !!instance && !!user && hasCeiling(user.permissions, "agents:read"),
    retry: false,
    refetchInterval: 10_000,
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      poolOf(client).read(signal, async (): Promise<SynthDetail | null> => {
        try {
          return await getSynth(instance!.id, signal);
        } catch (error) {
          if (error instanceof InstanceApiError && error.status === 404)
            return null;
          throw error;
        }
      }),
  };
}

/** The list projection does not carry per-instance execution. All views share four readers. */
export function useTelegramInstanceDetail(instance?: DetailKey) {
  const { user } = useAuth();
  const client = useQueryClient();
  return useQuery(detailOptions(client, user, instance));
}

/** The red dot at the account name reads only owned bot targets, with the same cache and admission bound. */
export function useTelegramInstanceDetails(instances: DetailKey[]) {
  const { user } = useAuth();
  const client = useQueryClient();
  return useQueries({
    queries: instances.map((instance) => detailOptions(client, user, instance)),
  });
}

/** How many people connected a bot to a synth; only its owner is told. */
export function useTelegramConnectedCount(
  instance: Pick<SynthView, "id" | "generation" | "access">,
) {
  const { user } = useAuth();
  const telegram = useTelegram();
  const eligible =
    telegram.known &&
    !!user &&
    instance.access === "owner" &&
    hasCeiling(user.permissions, "agents:read");
  const policy = useQuery({
    queryKey: [
      ...telegramBotsQueryPrefix,
      user?.id,
      user?.system_role,
      user?.permissions,
      "connected-count",
      instance.id,
      instance.generation,
      instance.access,
    ],
    queryFn: ({ signal }) => getTelegramPolicy(instance.id, signal),
    enabled: eligible,
    retry: false,
  });
  return eligible && !policy.isError ? (policy.data?.connected ?? 0) : 0;
}
