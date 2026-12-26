import {
  useQuery,
  useQueryClient,
  type QueryClient,
  type QueryKey,
  type UseQueryOptions,
} from "@tanstack/react-query";
import { useCallback, useContext, useEffect } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US-base";
import { useProductIdentity } from "@/core/product/context";
import { providerForReader } from "@/core/product/provider-display";

import {
  type FeaturesResponse,
  fetchFeatures,
  selectAgentInstances,
  selectBranding,
  selectCustomerAdministration,
  selectBrowserControlEnabled,
  selectMcpTasksEnabled,
  selectRunInputsEnabled,
  selectSubagentBatchesCapability,
  selectSynthTasks,
  selectStorageSpacesEnabled,
  selectStorageState,
  selectSeats,
  selectTelegram,
  type TelegramFeature,
  selectWorkspacePresentation,
} from "./api";
import { featuresKey } from "./where-text-goes";

const FAILURE_STANDS_MS = 30_000;

/**
 * Whether somebody already shows that the features can't be read. Asking again
 * makes them unknown anew. A page that then draws something else brings new
 * readers, and if each of them asked, it would never end.
 */
function failureStands(client: QueryClient, queryKey: QueryKey) {
  const query = client.getQueryCache().find({ queryKey });
  return (
    query?.state.status === "error" &&
    query.getObserversCount() > 0 &&
    Date.now() - query.state.errorUpdatedAt < FAILURE_STANDS_MS
  );
}

/** All feature observers share transport, retries and the identity's cache. */
export function useFeatures<T>(
  select: (features: FeaturesResponse) => T,
  options: Pick<
    UseQueryOptions<FeaturesResponse, Error, T>,
    "enabled" | "refetchInterval" | "refetchOnMount"
  > = {},
) {
  const { user } = useAuth();
  const queryKey = featuresKey(user?.id ?? null, user?.system_role ?? null);
  const client = useQueryClient();
  return useQuery({
    queryKey,
    queryFn: fetchFeatures,
    select,
    // Re-check when a consumer mounts or the window regains focus, preserving
    // live deployment changes and recovery after a temporary discovery failure.
    staleTime: 0,
    refetchOnMount: true,
    retryOnMount: !failureStands(client, queryKey),
    retry: 2,
    ...options,
  });
}

/**
 * Ask the server again. It observes nothing: another observer of a failed read
 * would repeat it by itself.
 */
export function useRefreshFeatures() {
  const client = useQueryClient();
  return useCallback(
    () => client.refetchQueries({ queryKey: ["features"], type: "active" }),
    [client],
  );
}

/** Support details belong to the current account and role. */
export function useBranding(options?: { enabled?: boolean }) {
  const installed = useProductIdentity()?.mode === "pack";
  const { data } = useFeatures(
    (features) => selectBranding(features, installed),
    options,
  );
  const { user } = useAuth();
  const t = useContext(I18nContext)?.t ?? enUS;
  return {
    ...providerForReader(
      user?.system_role,
      t.agentInstances.providerFallback,
      data,
    ),
    isLoading: data === undefined,
  };
}

/** Append the product name after the deployment answers feature discovery. */
export function useDocumentTitle(page: string, productName: string) {
  const { data } = useFeatures(selectBranding);
  const isLoading = data === undefined;
  useEffect(() => {
    const title = isLoading ? page : `${page} - ${productName}`;
    // App Router can stream a new head title after this client page mounts.
    // Compare the raw text because document.title normalizes whitespace.
    const update = () => {
      if (document.head.querySelector("title")?.textContent !== title) {
        document.title = title;
      }
    };
    update();
    const observer = new MutationObserver(update);
    observer.observe(document.head, {
      childList: true,
      characterData: true,
      subtree: true,
    });
    return () => observer.disconnect();
  }, [isLoading, page, productName]);
}

/**
 * Whether the Gateway accepts Queue/Steer inputs for an active run. A missing,
 * malformed or failed answer reads as off, so the composer keeps its ordinary
 * wait-while-streaming behaviour.
 */
export function useRunInputsEnabled(enabled = true) {
  const { data } = useFeatures(selectRunInputsEnabled);
  return enabled && data === true;
}

/** Whether synths do tasks at set times. Closed, every screen stays as released. */
export function useSynthTasks(): boolean {
  return useFeatures(selectSynthTasks).data === true;
}

export function useBrowserControlEnabled() {
  const { data, isPending } = useFeatures(selectBrowserControlEnabled);
  return {
    enabled: data ?? false,
    isLoading: isPending,
  };
}

export function useMcpTasksEnabled() {
  const { data, isPending } = useFeatures(selectMcpTasksEnabled);
  return {
    enabled: data ?? false,
    isLoading: isPending,
  };
}

/**
 * Fails closed: until the deployment has answered, nothing about Telegram
 * renders. A later failed read keeps the answer, so a Gateway restart does not
 * close an open dialog; the server still refuses by itself.
 */
export function useTelegram(
  enabled = true,
): TelegramFeature & { isLoading: boolean; unread: boolean } {
  const { data, isPending } = useFeatures(selectTelegram, { enabled });
  return {
    ...(data ?? selectTelegram(undefined)),
    isLoading: isPending,
    // Also after a failed first read, which says nothing either.
    unread: data === undefined,
  };
}

export function useStorageSpacesEnabled() {
  const { data, isPending, isError } = useFeatures(selectStorageSpacesEnabled);
  return { enabled: !isError && data === true, isLoading: isPending };
}

/** Storage administration is one of the technical screens. */
export function useSpacesPageVisible() {
  const { enabled } = useStorageSpacesEnabled();
  const { technicalScreens } = useWorkspacePresentation();
  return enabled && technicalScreens;
}

export function useStorage() {
  const query = useFeatures(selectStorageState, {
    refetchInterval: (query) =>
      !query.state.error &&
      ["not-assigned", "fault"].includes(
        selectStorageState(query.state.data).own,
      )
        ? 15_000
        : false,
  });
  return {
    ...(query.isError
      ? selectStorageState(undefined)
      : (query.data ?? selectStorageState(undefined))),
    isLoading: query.isPending,
    // Answered or given up on once. Asking again takes nothing back.
    isRead: query.isFetched,
    dataUpdatedAt: query.dataUpdatedAt,
    refetch: query.refetch,
  };
}

export function useAgentInstances(enabled = true) {
  const query = useFeatures(selectAgentInstances, { enabled });
  return {
    ...(query.isError
      ? selectAgentInstances(undefined)
      : (query.data ?? selectAgentInstances(undefined))),
    isLoading: query.isPending,
    dataUpdatedAt: query.dataUpdatedAt,
    refetch: query.refetch,
  };
}

export function useSeats() {
  const query = useFeatures(selectSeats);
  return !query.isError && query.data
    ? { ...query.data, isLoading: query.isPending }
    : null;
}

export function useSubagentBatchesCapability() {
  const { data, isPending } = useFeatures(selectSubagentBatchesCapability);
  return {
    repositoryAvailable: data?.repositoryAvailable ?? false,
    workerRunning: data?.workerRunning ?? false,
    maxRunning: data?.maxRunning ?? 0,
    isLoading: isPending,
  };
}

/**
 * The technical screens stay hidden until the server has said that this person
 * is shown them, so nothing appears for a moment and goes again. Hiding them is
 * presentation, not authorization.
 */
export function useWorkspacePresentation() {
  const { data, isPending, isError } = useFeatures(selectWorkspacePresentation);
  return {
    technicalScreens: data?.technicalScreens ?? false,
    isLoading: isPending,
    /** No answer, or only one from before the last failed read. */
    unread: isError || data === undefined,
  };
}

export function useCustomerAdministration() {
  const { data, isPending, isError } = useFeatures(
    selectCustomerAdministration,
  );
  const effective = isError ? undefined : data;
  return {
    pluginManagement: effective?.pluginManagement ?? false,
    localSkillManagement: effective?.localSkillManagement ?? false,
    localMcpManagement: effective?.localMcpManagement ?? false,
    providerOperations: effective?.providerOperations ?? false,
    isLoading: isPending,
  };
}
