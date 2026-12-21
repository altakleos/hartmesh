import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import { UnauthorizedError } from "@/core/api/errors";

import { loadModels } from "./api";
import { adoptStoredPicks } from "./pick";

export const MODELS_QUERY_KEY = ["models"] as const;

/** Load the list; old saved names are adopted only when loading worked. */
export async function loadModelsSortingPicks(signal?: AbortSignal) {
  const data = await loadModels(signal);
  adoptStoredPicks(data.models);
  return data;
}

export function useModels({ enabled = true }: { enabled?: boolean } = {}) {
  const { data, dataUpdatedAt, isLoading, isFetching, error, refetch } =
    useQuery({
      queryKey: MODELS_QUERY_KEY,
      queryFn: ({ signal }) => loadModelsSortingPicks(signal),
      enabled,
      // Surface persistent gateway failures promptly while retaining one retry
      // for transient startup or network errors.
      retry: (failureCount, queryError) =>
        !(queryError instanceof UnauthorizedError) && failureCount < 1,
      refetchOnWindowFocus: false,
      // Model config changes rarely and every subtask card mounts its own
      // observer of this query; without a staleTime each newly-mounted card
      // would refetch /api/models on mount (default staleTime: 0). Treat the
      // list as fresh for the session so a long conversation with many cards
      // issues one request, not one per card. The marks on a row (default,
      // not answering) are kept current by `useRefreshModels` instead.
      staleTime: Infinity,
    });
  return {
    models: data?.models ?? [],
    hasLoadedModels: data !== undefined,
    modelsLoadedAt: dataUpdatedAt,
    tokenUsageEnabled: data?.token_usage.enabled ?? false,
    isLoading,
    isFetching,
    error,
    refetch,
  };
}

/** Fetch the list again, so a row's marks follow the server without a reload. */
export function useRefreshModels() {
  const queryClient = useQueryClient();
  return useCallback(
    () => void queryClient.invalidateQueries({ queryKey: MODELS_QUERY_KEY }),
    [queryClient],
  );
}

/** Keep a refusal visible until a newer list contains a model. */
export function useModelRecovery(
  refused: boolean,
  loadedAt: number,
  hasModels: boolean,
  clear?: () => void,
) {
  const refresh = useRefreshModels();
  const refusedAt = useRef<number | null>(null);
  useEffect(() => {
    if (!refused) {
      refusedAt.current = null;
    } else if (refusedAt.current === null) {
      refusedAt.current = loadedAt;
      refresh();
    } else if (loadedAt > refusedAt.current && hasModels) {
      clear?.();
    }
  }, [refused, loadedAt, hasModels, clear, refresh]);
}
