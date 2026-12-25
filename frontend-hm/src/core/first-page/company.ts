import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { selectFirstPage } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";

import { fetchCompanyPage, putCompanyPageAway } from "./api";

/**
 * The page for setting the company up, for an administrator of an installation
 * that offers it. `offered` is undefined while that is still being asked.
 */
export function useCompanyPage() {
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const feature = useFeatures(selectFirstPage, { enabled: administrator });
  const offered = administrator ? feature.data : false;
  const account = user?.id;
  const client = useQueryClient();
  const queryKey = ["first-page-company", account];
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => fetchCompanyPage(account!, signal),
    enabled: offered === true && !!account,
    refetchOnWindowFocus: "always",
  });
  const away = useMutation({
    mutationFn: (value: boolean) => putCompanyPageAway(account!, value),
    onSettled: () => client.invalidateQueries({ queryKey }),
  });
  return {
    offered,
    data: offered ? query.data : undefined,
    failed: offered === true && query.isError && !query.data,
    retry: () => void query.refetch(),
    away,
  };
}
