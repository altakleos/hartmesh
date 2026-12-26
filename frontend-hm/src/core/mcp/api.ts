import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import type { MCPConfig, MCPServerConfig } from "./types";

export class MCPConfigRequestError extends Error {
  readonly status: number;
  constructor(
    status: number,
    message: string,
    /** The change was made; the page says in its own words what is left to do. */
    readonly saved = false,
  ) {
    super(message);
    this.name = "MCPConfigRequestError";
    this.status = status;
  }
  get isAdminRequired(): boolean {
    return this.status === 403;
  }
}

async function readErrorDetail(
  response: Response,
  fallback: string,
): Promise<string> {
  const error = (await response.json().catch(() => ({}))) as {
    detail?: unknown;
  };
  return typeof error.detail === "string" ? error.detail : fallback;
}

/** A failure after the change was stored. */
const wasSaved = (response: Response) =>
  response.headers.get("X-MCP-Config-Saved") === "true";

export async function loadMCPConfig() {
  const response = await fetch(`${getBackendBaseURL()}/api/mcp/config`);
  if (!response.ok) {
    throw new MCPConfigRequestError(
      response.status,
      await readErrorDetail(response, "Failed to load MCP configuration"),
    );
  }
  return response.json() as Promise<MCPConfig>;
}

export async function updateMCPConfig(config: MCPConfig) {
  const response = await fetch(`${getBackendBaseURL()}/api/mcp/config`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(config),
  });
  if (!response.ok) {
    throw new MCPConfigRequestError(
      response.status,
      await readErrorDetail(response, "Failed to update MCP configuration"),
    );
  }
  return response.json();
}

async function mutateMCPServerConfig(
  path: string,
  method: "POST" | "PUT" | "DELETE",
  body: unknown | undefined,
  fallback: string,
) {
  const request: RequestInit = { method };
  if (body !== undefined) {
    request.headers = {
      "Content-Type": "application/json",
    };
    request.body = JSON.stringify(body);
  }
  const response = await fetch(`${getBackendBaseURL()}${path}`, request);
  if (!response.ok) {
    throw new MCPConfigRequestError(
      response.status,
      await readErrorDetail(response, fallback),
      wasSaved(response),
    );
  }
  return response.json() as Promise<MCPConfig>;
}

export function createMCPServers(servers: Record<string, MCPServerConfig>) {
  return mutateMCPServerConfig(
    "/api/mcp/config/servers",
    "POST",
    { mcp_servers: servers },
    "Failed to add MCP servers",
  );
}

export function updateMCPServer(serverName: string, server: MCPServerConfig) {
  return mutateMCPServerConfig(
    "/api/mcp/config/server",
    "PUT",
    { server_name: serverName, server },
    "Failed to update MCP server",
  );
}

export function deleteMCPServer(serverName: string) {
  return mutateMCPServerConfig(
    `/api/mcp/config/servers/${encodeURIComponent(serverName)}`,
    "DELETE",
    undefined,
    "Failed to delete MCP server",
  );
}

export async function updateMCPServerState(
  serverName: string,
  enabled: boolean,
) {
  const response = await fetch(`${getBackendBaseURL()}/api/mcp/config`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      server_name: serverName,
      enabled,
    }),
  });
  if (!response.ok) {
    throw new MCPConfigRequestError(
      response.status,
      // Empty where the server gave no reason: the page has its own sentence.
      await readErrorDetail(response, ""),
      wasSaved(response),
    );
  }
  return response.json() as Promise<MCPConfig>;
}

const checkReasons = [
  "unreachable",
  "refused",
  "not-mcp",
  "timeout",
  "bad-token-format",
  "address-not-public",
  "interceptor-unavailable",
] as const;
type ConnectionCheckReason = (typeof checkReasons)[number];
export type ConnectionCheck =
  | { status: "connected"; tool_count: number }
  | { status: "failed"; reason: ConnectionCheckReason };

export async function checkMCPConnection(
  name: string,
  signal: AbortSignal,
): Promise<ConnectionCheck> {
  const response = await fetch(
    `${getBackendBaseURL()}/api/mcp/config/servers/${encodeURIComponent(name)}/check`,
    {
      method: "POST",
      signal: AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
      cache: "no-store",
    },
  );
  if (!response.ok)
    throw new MCPConfigRequestError(
      response.status,
      "Connection check unavailable",
    );
  const data: unknown = await response.json();
  if (typeof data === "object" && data !== null && "status" in data) {
    if (
      data.status === "connected" &&
      "tool_count" in data &&
      typeof data.tool_count === "number" &&
      Number.isSafeInteger(data.tool_count) &&
      data.tool_count >= 0
    )
      return { status: "connected", tool_count: data.tool_count };
    if (data.status === "failed" && "reason" in data) {
      const reason = checkReasons.find(
        (candidate) => candidate === data.reason,
      );
      if (reason) return { status: "failed", reason };
    }
  }
  throw new Error("Connection check unavailable");
}
