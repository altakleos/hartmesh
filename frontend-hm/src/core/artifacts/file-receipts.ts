import { useQuery, type QueryClient } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";

import { useConversationSharing } from "./conversation-sharing";

type Receipts = Record<string, { kept?: string }>;

const emptyReceipts: Receipts = {};
const key = (account: string | undefined, threadId: string) =>
  ["artifact-receipts", account, threadId] as const;

export function useArtifactFileReceipts(threadId: string) {
  const { user } = useAuth();
  const kept = useQuery({
    queryKey: key(user?.id, threadId),
    queryFn: () => emptyReceipts,
    initialData: emptyReceipts,
    enabled: false,
    gcTime: Infinity,
  }).data;
  const shared = useConversationSharing(threadId);
  return Object.fromEntries(
    [...new Set([...Object.keys(kept), ...Object.keys(shared)])].map((path) => [
      path,
      { ...kept[path], ...shared[path] },
    ]),
  );
}

export function recordArtifactFileReceipt(
  client: QueryClient,
  account: string | undefined,
  threadId: string | undefined,
  path: string,
  receipt: { kept: string },
) {
  if (!account || !threadId) return;
  client.setQueryData<Receipts>(key(account, threadId), (current) => ({
    ...current,
    [path]: { ...current?.[path], ...receipt },
  }));
}

export function clearArtifactFileReceipt(
  client: QueryClient,
  account: string | undefined,
  destination: "kept",
  copiedPath: string,
) {
  if (!account) return;
  for (const [queryKey, receipts] of client.getQueriesData<Receipts>({
    queryKey: ["artifact-receipts", account],
  })) {
    if (!receipts) continue;
    for (const [path, receipt] of Object.entries(receipts)) {
      if (receipt[destination] !== copiedPath) continue;
      client.setQueryData<Receipts>(queryKey, (current) => ({
        ...current,
        [path]: {
          ...current?.[path],
          [destination]: undefined,
        },
      }));
    }
  }
}
