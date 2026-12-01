import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features";

import { hasCeiling } from "./presentation";
import { getNotices } from "./synths";

export const SYNTH_NOTICES = "synth-notices";

/** What is new for the person, and what an administrator still has to settle. */
export function useSynthNotices() {
  const { user } = useAuth();
  const feature = useAgentInstances();
  const enabled =
    feature.known &&
    feature.enabled &&
    !!user &&
    hasCeiling(user.permissions, "agents:read");
  const query = useQuery({
    queryKey: [SYNTH_NOTICES, user?.id, user?.system_role, user?.permissions],
    queryFn: ({ signal }) => getNotices(signal),
    enabled,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  const data = enabled && !query.isError ? query.data : undefined;
  return {
    newForMe: data?.new_for_me ?? 0,
    ownerless: data?.ownerless ?? 0,
  };
}
