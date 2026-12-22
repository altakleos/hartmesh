import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { toast } from "sonner";

import { useAuth } from "@/core/auth/AuthProvider";

import {
  createMCPServers,
  deleteMCPServer,
  loadMCPConfig,
  MCPConfigRequestError,
  updateMCPServer,
  updateMCPServerState,
} from "./api";
import type { MCPConfig, MCPServerConfig } from "./types";

export function useMCPConfig() {
  const { user } = useAuth();
  const { data, isLoading, error } = useQuery({
    queryKey: ["mcpConfig", user?.id, user?.system_role],
    queryFn: () => loadMCPConfig(),
    retry: (count, error) =>
      !(error instanceof MCPConfigRequestError) && count < 3,
  });
  return { config: data, isLoading, error };
}

interface EnableMCPServerVariables {
  serverName: string;
  enabled: boolean;
}

/**
 * Every write answers with the whole list. The page shows that at once, so a
 * list that cannot be read again, or not yet, does not hide what was changed.
 */
function showWritten(queryClient: QueryClient, { mcp_servers }: MCPConfig) {
  queryClient.setQueriesData<MCPConfig>(
    { queryKey: ["mcpConfig"] },
    (config) => config && { ...config, mcp_servers },
  );
  void queryClient.invalidateQueries({ queryKey: ["mcpConfig"] });
}

export function getEnableMCPServerMutationOptions(queryClient: QueryClient) {
  return {
    mutationFn: ({ serverName, enabled }: EnableMCPServerVariables) =>
      updateMCPServerState(serverName, enabled),
    onSuccess: (written: MCPConfig) => showWritten(queryClient, written),
    // The page says what was refused. It does not wait for the list, which
    // shows whether the change was made after all.
    onError: () => {
      void queryClient.invalidateQueries({ queryKey: ["mcpConfig"] });
    },
  };
}

export function useEnableMCPServer() {
  const queryClient = useQueryClient();
  return useMutation(getEnableMCPServerMutationOptions(queryClient));
}

export type MCPServerMutationVariables =
  | {
      operation: "create";
      servers: Record<string, MCPServerConfig>;
    }
  | {
      operation: "update";
      serverName: string;
      server: MCPServerConfig;
    }
  | {
      operation: "delete";
      serverName: string;
    };

export function getMCPServerMutationOptions(queryClient: QueryClient) {
  return {
    mutationFn: (variables: MCPServerMutationVariables) => {
      switch (variables.operation) {
        case "create":
          return createMCPServers(variables.servers);
        case "update":
          return updateMCPServer(variables.serverName, variables.server);
        case "delete":
          return deleteMCPServer(variables.serverName);
      }
    },
    onSuccess: (written: MCPConfig) => showWritten(queryClient, written),
    onError: (error: Error) => {
      if (!(error instanceof MCPConfigRequestError && error.saved))
        return void toast.error(error.message);
      // The change was stored: the list is read again, and the page keeps the
      // sentence about what is left to do.
      void queryClient.invalidateQueries({ queryKey: ["mcpConfig"] });
    },
  };
}

export function useMCPServerMutation() {
  const queryClient = useQueryClient();
  return useMutation(getMCPServerMutationOptions(queryClient));
}
