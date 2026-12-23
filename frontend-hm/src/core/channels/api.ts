import { GatewayApiError, throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import type {
  ChannelConnectResponse,
  ChannelConnectStatus,
  ChannelConnection,
  ChannelConnectionsResponse,
  ChannelProviderId,
  ChannelProvider,
  ChannelProvidersResponse,
  ChannelRuntimeConfigValues,
  ChannelSetupReason,
} from "./types";

function channelsUrl(path: string): string {
  return `${getBackendBaseURL()}/api/channels${path}`;
}

export async function switchSharedApp(
  provider: string,
  switched_on: boolean,
  signal: AbortSignal,
) {
  const response = await fetch(
    channelsUrl(`/${encodeURIComponent(provider)}/switch`),
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ switched_on }),
      signal,
    },
  );
  if (!response.ok)
    await throwGatewayApiError(response, "Unable to update chat availability");
}

export async function listChannelProviders(
  signal?: AbortSignal,
): Promise<ChannelProvidersResponse> {
  const response = signal
    ? await fetch(channelsUrl("/providers"), { signal, cache: "no-store" })
    : await fetch(channelsUrl("/providers"));
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load channel providers: ${response.statusText}`,
    );
  }
  return response.json() as Promise<ChannelProvidersResponse>;
}

export async function listChannelConnections(
  signal?: AbortSignal,
): Promise<ChannelConnection[]> {
  const response = signal
    ? await fetch(channelsUrl("/connections"), { signal, cache: "no-store" })
    : await fetch(channelsUrl("/connections"));
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to load channel connections: ${response.statusText}`,
    );
  }
  const data = (await response.json()) as ChannelConnectionsResponse;
  // Older Gateways also listed managed bots. Only a server-verified
  // personal Telegram account can be unlinked or confirm a receipt.
  return data.connections.filter(
    (row) => row.provider !== "telegram" || row.personal_binding === true,
  );
}

export async function connectChannelProvider(
  provider: ChannelProviderId,
  options?: { signal?: AbortSignal; groupName?: string },
): Promise<ChannelConnectResponse> {
  const response = await fetch(
    channelsUrl(`/${encodeURIComponent(provider)}/connect`),
    {
      method: "POST",
      signal: options?.signal,
      ...(options?.groupName
        ? {
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ group_name: options.groupName }),
          }
        : {}),
    },
  );
  if (response.status === 409 || response.status === 429) {
    throw new GatewayApiError(
      "Could not issue a connection code",
      response.status === 409
        ? "channel_settings_changed"
        : "channel_code_limit",
      "",
      response.status === 429
        ? { expiry: response.headers.get("X-First-Code-Expires-At") }
        : {},
      response.status,
    );
  }
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to connect ${provider}: ${response.statusText}`,
    );
  }
  return response.json() as Promise<ChannelConnectResponse>;
}

export async function getChannelConnectStatus(
  provider: ChannelProviderId,
  attemptId: string,
  signal: AbortSignal,
): Promise<ChannelConnectStatus> {
  const response = await fetch(
    channelsUrl(
      `/${encodeURIComponent(provider)}/connect/${encodeURIComponent(attemptId)}`,
    ),
    { signal, cache: "no-store" },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to check ${provider} connection: ${response.statusText}`,
    );
  }
  return response.json() as Promise<ChannelConnectStatus>;
}

/** The reason and fields of a refused save; the server's words are not kept. */
async function setupRefusal(
  response: Response,
): Promise<{ reason?: ChannelSetupReason; fields?: string[] }> {
  const body = (await response.json().catch(() => null)) as {
    detail?: { code?: unknown; params?: { fields?: unknown } };
  } | null;
  const { code, params } = body?.detail ?? {};
  if (typeof code !== "string") return {};
  return {
    reason: code as ChannelSetupReason,
    fields: Array.isArray(params?.fields)
      ? params.fields.filter((field) => typeof field === "string")
      : [],
  };
}

/**
 * How long to wait for a save. The server checks the keys, stops the running
 * transport and waits for the new one: about 50 s for a catalog app and more
 * behind a reconnect already under way, about 110 s for Slack without one.
 */
export const CHANNEL_SAVE_TIMEOUT_MS = 120_000;

export async function configureChannelProvider(
  provider: ChannelProviderId,
  values: ChannelRuntimeConfigValues,
  signal?: AbortSignal,
): Promise<ChannelProvider> {
  const response = await fetch(
    channelsUrl(`/${encodeURIComponent(provider)}/runtime-config`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values }),
      signal,
    },
  );
  if (
    response.status === 400 ||
    response.status === 424 ||
    response.status === 503
  ) {
    throw new GatewayApiError(
      "Could not save channel settings",
      response.status === 400
        ? "channel_setup_rejected"
        : "channel_setup_unavailable",
      "",
      response.status === 400 ? await setupRefusal(response) : {},
      response.status,
    );
  }
  if (response.status === 409) {
    const body = (await response
      .clone()
      .json()
      .catch(() => null)) as {
      reason?: unknown;
    } | null;
    if (body?.reason === "way-not-offered")
      throw new GatewayApiError(
        "Could not save channel settings",
        "way-not-offered",
        "",
        {},
        409,
      );
  }
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to configure ${provider}: ${response.statusText}`,
    );
  }
  return response.json() as Promise<ChannelProvider>;
}

export async function disconnectChannelConnection(
  connectionId: string,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(
    channelsUrl(`/connections/${encodeURIComponent(connectionId)}`),
    { method: "DELETE", signal },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to disconnect channel: ${response.statusText}`,
    );
  }
}

export async function disconnectChannelProvider(
  provider: ChannelProviderId,
  signal?: AbortSignal,
): Promise<ChannelProvider> {
  const response = await fetch(
    channelsUrl(`/${encodeURIComponent(provider)}/runtime-config`),
    {
      method: "DELETE",
      ...(signal && { signal }),
      headers: { "X-HartMesh-Channel-Action": "disable-for-everyone" },
    },
  );
  if (!response.ok) {
    await throwGatewayApiError(
      response,
      `Failed to disconnect ${provider}: ${response.statusText}`,
    );
  }
  const updated = (await response.json()) as ChannelProvider;
  if (updated.provider !== provider || updated.configured !== false)
    throw new Error("Unconfirmed channel shutdown");
  return updated;
}

type ScanSession = {
  id: string;
  status:
    | "pending"
    | "scanned"
    | "verification_required"
    | "confirmed"
    | "expired"
    | "failed";
  qrcode_content: string;
};
export async function scanWechat(
  signal: AbortSignal,
  id?: string,
  verify?: string,
) {
  const url = channelsUrl(
    "/wechat/qr-login" + (id ? "/" + encodeURIComponent(id) + "/poll" : ""),
  );
  const response = await fetch(url, {
    signal,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ verify_code: verify }),
  });
  if (!response.ok) throw new Error("Unable to pair");
  return response.json() as Promise<ScanSession>;
}
export function cancelScan(id: string) {
  return fetch(channelsUrl("/wechat/qr-login/" + encodeURIComponent(id)), {
    method: "DELETE",
  });
}
