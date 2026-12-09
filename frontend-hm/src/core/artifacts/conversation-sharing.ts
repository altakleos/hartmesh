import { useQuery, type QueryClient } from "@tanstack/react-query";

import { fetch } from "../api/fetcher";
import { useAuth } from "../auth/AuthProvider";
import { getBackendBaseURL } from "../config";
import { type SharedFileInfo } from "../shared/api";

export type ConversationPublication = Pick<
  SharedFileInfo,
  | "path"
  | "name"
  | "publication_id"
  | "published_at"
  | "can_remove"
  | "revision"
>;

type SharedReceipts = Record<
  string,
  { published: string; publication?: ConversationPublication }
>;

const emptyReceipts: SharedReceipts = {};
const queryPrefix = (viewer: string | undefined) =>
  ["conversation-sharing", viewer] as const;
const queryKey = (viewer: string | undefined, threadId: string) =>
  [...queryPrefix(viewer), threadId] as const;

async function readConversationSharing(threadId: string, signal: AbortSignal) {
  const response = await fetch(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/shared-files`,
    { cache: "no-store", signal },
  );
  if (!response.ok) throw new Error("Could not read conversation sharing");
  const files = (await response.json()) as {
    files: { path: string; publication: ConversationPublication }[];
  };
  return Object.fromEntries(
    files.files.map(({ path, publication }) => [
      path,
      { published: publication.path, publication },
    ]),
  );
}

export function useConversationSharing(threadId: string, read = false) {
  const { user } = useAuth();
  return (
    useQuery({
      queryKey: queryKey(user?.id, threadId),
      queryFn: ({ signal }) => readConversationSharing(threadId, signal),
      enabled: read && Boolean(user && threadId),
      retry: false,
      gcTime: 0,
      refetchOnWindowFocus: false,
    }).data ?? emptyReceipts
  );
}

export async function recordConversationPublication(
  client: QueryClient,
  viewer: string | undefined,
  threadId: string | undefined,
  sourcePath: string,
  file: SharedFileInfo,
  alreadyShared: boolean,
) {
  if (!viewer || !threadId) return;
  const key = queryKey(viewer, threadId);
  if (alreadyShared && file.from_thread_id !== threadId) {
    void client.invalidateQueries({ queryKey: key });
    return;
  }
  // A lookup already in flight could predate the publish.
  await client.cancelQueries({ queryKey: key });
  client.setQueryData<SharedReceipts>(key, (current) => {
    const prior = current?.[sourcePath]?.publication;
    return {
      ...current,
      [sourcePath]: {
        published: file.path,
        publication: alreadyShared
          ? prior?.path === file.path
            ? prior
            : undefined
          : file,
      },
    };
  });
  void client.invalidateQueries({ queryKey: key });
}

export async function clearConversationPublication(
  client: QueryClient,
  viewer: string | undefined,
  publication: { path: string; publication_id?: string | null },
) {
  if (!viewer) return;
  const prefix = queryPrefix(viewer);
  await client.cancelQueries({ queryKey: prefix });
  client.setQueriesData<SharedReceipts>({ queryKey: prefix }, (current) => {
    if (!current) return current;
    return Object.fromEntries(
      Object.entries(current).filter(
        ([, receipt]) =>
          receipt.published !== publication.path ||
          (receipt.publication?.publication_id &&
            receipt.publication.publication_id !== publication.publication_id),
      ),
    );
  });
  void client.invalidateQueries({ queryKey: prefix });
}
