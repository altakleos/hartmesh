import { useQuery, type QueryClient } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";

import type { SharedFileInfo } from "@/core/shared/api";

type Receipt = {
  kept?: string;
  published?: string;
  publication?: SharedFileInfo;
};
type Destination = "kept" | "published";
type Receipts = Record<string, Receipt>;

const emptyReceipts: Receipts = {};
const key = (account: string | undefined, threadId: string) =>
  ["artifact-receipts", account, threadId] as const;

export function useArtifactFileReceipts(threadId: string) {
  const { user } = useAuth();
  return useQuery({
    queryKey: key(user?.id, threadId),
    queryFn: () => emptyReceipts,
    initialData: emptyReceipts,
    enabled: false,
    gcTime: Infinity,
  }).data;
}

export function recordArtifactFileReceipt(
  client: QueryClient,
  account: string | undefined,
  threadId: string | undefined,
  path: string,
  receipt: Receipt,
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
  destination: Destination,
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
          ...(destination === "published" && { publication: undefined }),
        },
      }));
    }
  }
}
