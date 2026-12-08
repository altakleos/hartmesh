import { useQuery, type QueryClient } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";

type Receipt = { kept?: string; published?: string };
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
  destination: keyof Receipt,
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
        [path]: { ...current?.[path], [destination]: undefined },
      }));
    }
  }
}
