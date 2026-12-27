import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { isLostRead, lostReadRetry } from "@/core/api/lost-read";
import { useAuth } from "@/core/auth/AuthProvider";

import { getInstanceLifecycle, InstanceApiError } from "./api";
import type { ConversationDetailStatus } from "./conversation-presentation";
import { hasCeiling } from "./presentation";
import { getParticipants, getSynth, isOwner } from "./synths";

export const CONVERSATION_PEOPLE = "conversation-people";

/** The people of one conversation, its kind and whether the reader left it. */
export function useConversationPeople(
  instance: string | null,
  threadId: string,
  enabled: boolean,
) {
  const { user } = useAuth();
  const readable =
    enabled &&
    !!instance &&
    !!user &&
    hasCeiling(user.permissions, "threads:read");
  const query = useQuery({
    queryKey: [
      CONVERSATION_PEOPLE,
      user?.id,
      user?.system_role,
      user?.permissions,
      instance,
      threadId,
    ],
    queryFn: ({ signal }) => getParticipants(instance!, threadId, signal),
    enabled: readable,
    retry: false,
    staleTime: 0,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });
  const data = readable && !query.isError ? query.data : undefined;
  return {
    people: data?.participants,
    kind: data?.kind ?? null,
    requesterId: data?.requester_id ?? null,
    left:
      readable &&
      query.error instanceof InstanceApiError &&
      query.error.status === 404,
    refresh: query.refetch,
  };
}

export function useConversationDetails(
  instance: string | null,
  {
    enabled,
    refreshKey,
    fullRefusal = null,
  }: { enabled: boolean; refreshKey: string; fullRefusal?: number | null },
) {
  const { user } = useAuth();
  const readable =
    enabled &&
    !!instance &&
    !!user &&
    hasCeiling(user.permissions, "agents:read");
  const scope = [
    "conversation-agent",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance,
  ];
  const client = useQueryClient();
  const detailKey = [...scope, "detail", fullRefusal];
  type Read = { filesFull: boolean; refused?: boolean };
  const detail = useQuery({
    queryKey: detailKey,
    queryFn: async ({ signal }) => {
      const synth = await getSynth(instance!, signal).catch((error) => {
        // A real answer withdraws what was known: no later lost read restores it.
        const known = client.getQueryData<Read>(detailKey);
        if (known && error instanceof InstanceApiError && !isLostRead(error))
          known.refused = true;
        throw error;
      });
      const previous = client.getQueryData<Read>(detailKey);
      return {
        synth,
        filesFull:
          synth.home?.files_full ?? previous?.filesFull ?? fullRefusal !== null,
      };
    },
    refetchInterval: (query) =>
      (query.state.data?.filesFull ?? fullRefusal !== null) ? 30_000 : false,
    enabled: readable,
    ...lostReadRetry,
    staleTime: 0,
    gcTime: 0,
  });
  // A lost refresh leaves a box that worked as it was.
  const failed =
    detail.isError &&
    !(
      isLostRead(detail.error) &&
      detail.data &&
      !(detail.data as Read).refused
    );
  const current = readable && !failed ? (detail.data?.synth ?? null) : null;
  const previous = useRef<{ scope: string; key: string } | null>(null);
  const identity = JSON.stringify([scope, readable, fullRefusal]);
  const refetch = detail.refetch;
  useEffect(() => {
    const last = previous.current;
    previous.current = { scope: identity, key: refreshKey };
    if (readable && last?.scope === identity && last.key !== refreshKey)
      void refetch();
  }, [identity, readable, refreshKey, refetch]);
  const lifecycle = useQuery({
    queryKey: [...scope, "lifecycle", current?.generation, current?.access],
    queryFn: ({ signal }) => getInstanceLifecycle(instance!, signal),
    enabled:
      readable &&
      current !== null &&
      current.status === "suspended" &&
      isOwner(current),
    ...lostReadRetry,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: (query) =>
      query.state.data?.operations.some((operation) => !operation.complete)
        ? 10_000
        : false,
    refetchIntervalInBackground: false,
  });
  const observedPending = useRef<{ scope: string; ids: Set<string> } | null>(
    null,
  );
  useEffect(() => {
    if (!readable || observedPending.current?.scope !== identity)
      observedPending.current = { scope: identity, ids: new Set() };
    if (!readable || lifecycle.isError || !lifecycle.data) return;
    const previousIds = observedPending.current.ids;
    const completed = lifecycle.data.operations.some(
      (operation) =>
        operation.complete && previousIds.has(operation.operation_id),
    );
    observedPending.current = {
      scope: identity,
      ids: new Set(
        lifecycle.data.operations
          .filter((operation) => !operation.complete)
          .map((operation) => operation.operation_id),
      ),
    };
    // A receipt proves the operation ended, not that the agent became active.
    if (completed) void refetch();
  }, [identity, lifecycle.data, lifecycle.isError, readable, refetch]);
  const status: ConversationDetailStatus = !readable
    ? "forbidden"
    : failed
      ? detail.error instanceof InstanceApiError && detail.error.status === 404
        ? "not-found"
        : detail.error instanceof InstanceApiError &&
            detail.error.status === 403
          ? "forbidden"
          : "error"
      : detail.isPending
        ? "loading"
        : "ready";
  return {
    detail: current,
    filesFull: detail.data?.filesFull ?? fullRefusal !== null,
    status,
    operations: lifecycle.isError ? [] : (lifecycle.data?.operations ?? []),
    pending:
      !lifecycle.isError &&
      lifecycle.data?.operations.some((operation) => !operation.complete) ===
        true,
    refresh: refetch,
  };
}
