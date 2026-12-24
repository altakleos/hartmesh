import { useQuery } from "@tanstack/react-query";

import { readAccessible } from "@/core/attention/read";
import { useAuth } from "@/core/auth/AuthProvider";

import { listInput, type InboxView } from "./api";

export function mayRead(user: ReturnType<typeof useAuth>["user"]) {
  return (
    !!user &&
    (!user.permissions ||
      user.permissions.some((p) =>
        ["*", "agents:*", "agents:read"].includes(p),
      ))
  );
}

export function useAttention(
  view: InboxView = "pending",
  offset = 0,
  work?: string,
  enabled = true,
) {
  const { user } = useAuth();
  return useQuery({
    queryKey: [
      "attention",
      user?.id,
      user?.system_role,
      user?.permissions,
      view,
      offset,
      work,
    ],
    queryFn: ({ signal }) =>
      readAccessible(listInput(view, offset, work, signal)),
    enabled: enabled && mayRead(user),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 30000,
    refetchIntervalInBackground: false,
  });
}
