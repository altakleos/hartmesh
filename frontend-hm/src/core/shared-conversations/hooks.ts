import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import { useFeatures } from "@/core/features";

import { ownSnapshots, snapshotDetail, snapshotList } from "./api";
import {
  sharedConversationOperations,
  type OwnSnapshots,
  type RetainedSharedFile,
  type SharingOperation,
} from "./protocol";

export function useSharing() {
  const { user } = useAuth();
  const discovery = useFeatures(sharedConversationOperations);
  return {
    account: user?.id,
    canUndo: !!user && hasCeiling(user.permissions, "threads:delete"),
    settled: !discovery.isPending,
    failed: discovery.isError,
    refresh: discovery.refetch,
    scope: JSON.stringify([user?.id, user?.system_role, user?.permissions]),
    can: (action: SharingOperation) =>
      !!user &&
      hasCeiling(user.permissions, "threads:read") &&
      (action === "read" || hasCeiling(user.permissions, "threads:write")) &&
      (action !== "publish" || hasCeiling(user.permissions, "runs:read")) &&
      !discovery.isError &&
      Array.isArray(discovery.data) &&
      discovery.data.includes(action),
  };
}
export function useSnapshotList(enabled: boolean, scope: string) {
  return useInfiniteQuery({
    queryKey: ["shared-conversations", scope, "list"],
    queryFn: ({ signal, pageParam }) => snapshotList(signal, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_before ?? undefined,
    select: (result) => ({
      conversations: result.pages.flatMap((page) => page.conversations),
      truncated: result.pages.at(-1)?.truncated ?? false,
    }),
    enabled,
    retry: false,
    gcTime: 0,
  });
}
export function useOwnSnapshots(
  enabled: boolean,
  scope: string,
  threadId?: string,
) {
  const client = useQueryClient();
  const queryKey = ["shared-conversations", scope, "mine", threadId] as const;
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      const response = await ownSnapshots(signal, threadId);
      const next = response.conversations[0];
      if (!threadId || next?.current !== null) return response;

      const previous =
        client.getQueryData<OwnSnapshots>(queryKey)?.conversations[0];
      // A running reply can make comparison unavailable for the same copy.
      return previous?.publication_id === next.publication_id
        ? { conversations: [{ ...next, current: previous.current }] }
        : response;
    },
    enabled,
    retry: false,
    gcTime: 0,
  });
  return { query, queryKey };
}

export function useSnapshotDetail(
  id: string | undefined,
  enabled: boolean,
  scope: string,
) {
  return useQuery({
    queryKey: ["shared-conversations", scope, "detail", id],
    queryFn: ({ signal }) => snapshotDetail(id!, signal),
    enabled: enabled && !!id,
    retry: false,
    gcTime: 0,
  });
}
export function retainedSharedFilesKey(scope: string) {
  return ["shared-conversation-removal", scope] as const;
}

export function useRetainedSharedFiles(scope: string) {
  return useQuery<RetainedSharedFile[]>({
    queryKey: retainedSharedFilesKey(scope),
    enabled: false,
  }).data;
}

export function useRefreshShared() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [["shared-conversations"], ["files", "shared"], ["file-browser"]].map(
        (queryKey) => client.invalidateQueries({ queryKey }),
      ),
    );
}
