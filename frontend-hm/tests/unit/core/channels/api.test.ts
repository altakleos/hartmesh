import { beforeEach, describe, expect, test, rs } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({
  fetch: rs.fn(),
}));

rs.mock("@/core/config", () => ({
  getBackendBaseURL: () => "/backend",
}));

import { fetch as fetcher } from "@/core/api/fetcher";
import {
  configureChannelProvider,
  connectChannelProvider,
  disconnectChannelConnection,
  disconnectChannelProvider,
  listChannelConnections,
  listChannelProviders,
} from "@/core/channels/api";

const mockedFetch = rs.mocked(fetcher);

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: status >= 400 ? "Bad Request" : "OK",
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  mockedFetch.mockReset();
});

describe("channels api", () => {
  test("loads provider catalog", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        enabled: true,
        providers: [
          {
            provider: "telegram",
            display_name: "Telegram",
            enabled: true,
            configured: true,
            auth_mode: "deep_link",
            connection_status: "not_connected",
            credential_values: {
              bot_token: "********",
              bot_username: "deerflow_bot",
            },
          },
        ],
      }),
    );

    await expect(listChannelProviders()).resolves.toMatchObject({
      enabled: true,
      providers: [
        {
          provider: "telegram",
          display_name: "Telegram",
          credential_values: {
            bot_token: "********",
            bot_username: "deerflow_bot",
          },
        },
      ],
    });
    expect(mockedFetch).toHaveBeenCalledWith("/backend/api/channels/providers");
  });

  test("loads current user's connections", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        connections: [
          {
            id: "connection-1",
            personal_binding: true,
            provider: "telegram",
            status: "connected",
            external_account_name: "Alice",
            scopes: [],
            metadata: {},
          },
        ],
      }),
    );

    await expect(listChannelConnections()).resolves.toMatchObject([
      { id: "connection-1", provider: "telegram", status: "connected" },
    ]);
    expect(mockedFetch).toHaveBeenCalledWith(
      "/backend/api/channels/connections",
    );
  });

  test("withholds unverified Telegram accounts from Settings and receipt polling", async () => {
    const telegram = { provider: "telegram", status: "connected" };
    const verified = { ...telegram, id: "verified", personal_binding: true };
    const slack = { provider: "slack", id: "legacy", status: "connected" };
    for (const signal of [undefined, new AbortController().signal]) {
      mockedFetch.mockResolvedValueOnce(
        jsonResponse(200, {
          connections: [
            {
              ...telegram,
              id: "managed",
              metadata: { personal_binding: true },
            },
            { ...telegram, id: "invalid", personal_binding: "true" },
            { ...telegram, id: "denied", personal_binding: false },
            verified,
            slack,
          ],
        }),
      );
      await expect(listChannelConnections(signal)).resolves.toEqual([
        verified,
        slack,
      ]);
    }
  });

  test("starts a provider connection flow", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        provider: "telegram",
        mode: "deep_link",
        url: "https://t.me/deerflow_bot?start=state",
        code: "state",
        instruction: "Send /start state to this workspace's Telegram bot.",
        expires_in: 600,
      }),
    );

    await expect(connectChannelProvider("telegram")).resolves.toMatchObject({
      provider: "telegram",
      url: "https://t.me/deerflow_bot?start=state",
      instruction: "Send /start state to this workspace's Telegram bot.",
    });
    expect(mockedFetch).toHaveBeenCalledWith(
      "/backend/api/channels/telegram/connect",
      { method: "POST" },
    );
  });

  test("starts a binding-code connection flow", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        provider: "slack",
        mode: "binding_code",
        url: null,
        code: "abc123",
        instruction: "Send /connect abc123 to this workspace's Slack bot.",
        expires_in: 600,
      }),
    );

    await expect(connectChannelProvider("slack")).resolves.toMatchObject({
      provider: "slack",
      url: null,
      code: "abc123",
      instruction: "Send /connect abc123 to this workspace's Slack bot.",
    });
  });

  test("submits runtime provider configuration", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        provider: "slack",
        display_name: "Slack",
        enabled: true,
        configured: true,
        connectable: true,
        auth_mode: "binding_code",
        connection_status: "not_connected",
      }),
    );

    await expect(
      configureChannelProvider("slack", {
        bot_token: "xoxb-ui",
        app_token: "xapp-ui",
      }),
    ).resolves.toMatchObject({
      provider: "slack",
      configured: true,
      connectable: true,
    });
    expect(mockedFetch).toHaveBeenCalledWith(
      "/backend/api/channels/slack/runtime-config",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          values: { bot_token: "xoxb-ui", app_token: "xapp-ui" },
        }),
      },
    );
  });

  test("disconnects a channel connection", async () => {
    mockedFetch.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(
      disconnectChannelConnection("connection-1"),
    ).resolves.toBeUndefined();
    expect(mockedFetch).toHaveBeenCalledWith(
      "/backend/api/channels/connections/connection-1",
      { method: "DELETE" },
    );
  });

  test("disconnects provider runtime configuration", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(200, {
        provider: "slack",
        display_name: "Slack",
        enabled: true,
        configured: false,
        connectable: false,
        auth_mode: "binding_code",
        connection_status: "not_connected",
      }),
    );

    await expect(disconnectChannelProvider("slack")).resolves.toMatchObject({
      provider: "slack",
      configured: false,
      connection_status: "not_connected",
    });
    expect(mockedFetch).toHaveBeenCalledWith(
      "/backend/api/channels/slack/runtime-config",
      {
        method: "DELETE",
        headers: { "X-HartMesh-Channel-Action": "disable-for-everyone" },
      },
    );
  });

  test("uses backend detail for failed requests", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(400, { detail: "Channel provider is not configured" }),
    );

    await expect(connectChannelProvider("slack")).rejects.toThrow(
      "Channel provider is not configured",
    );
  });
});

test("reads only the specified binding receipt and never caches it", async () => {
  const { getChannelConnectStatus } = await import("@/core/channels/api");
  const signal = new AbortController().signal;
  mockedFetch.mockResolvedValueOnce(
    jsonResponse(200, { connection_id: "this-account" }),
  );
  await expect(
    getChannelConnectStatus("slack", "id/1", signal),
  ).resolves.toEqual({ connection_id: "this-account" });
  expect(mockedFetch).toHaveBeenCalledWith(
    "/backend/api/channels/slack/connect/id%2F1",
    { signal, cache: "no-store" },
  );
});

test("an acknowledged shutdown must identify the provider and confirm it is off", async () => {
  for (const body of [
    { provider: "discord", configured: false },
    { provider: "slack", configured: true },
    {},
  ]) {
    mockedFetch.mockResolvedValueOnce(jsonResponse(200, body));
    await expect(disconnectChannelProvider("slack")).rejects.toThrow();
  }
});

test("channel setup and issuance preserve refusal status without exposing server details", async () => {
  mockedFetch.mockResolvedValueOnce(
    jsonResponse(400, {
      detail: {
        code: "keys-swapped",
        message: "private diagnostic",
        params: { fields: ["bot_token", 7, { private: 1 }, "app_token"] },
      },
    }),
  );
  await expect(
    configureChannelProvider("slack", { token: "example" }),
  ).rejects.toMatchObject({
    code: "channel_setup_rejected",
    detail: "",
    params: { reason: "keys-swapped", fields: ["bot_token", "app_token"] },
  });

  for (const [status, request] of [
    [409, () => connectChannelProvider("slack")],
    [429, () => connectChannelProvider("slack")],
    [400, () => configureChannelProvider("slack", { token: "example" })],
    [503, () => configureChannelProvider("slack", { token: "example" })],
  ] as const) {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse(status, { detail: "private diagnostic" }),
    );
    await expect(request()).rejects.toMatchObject({
      status,
      message: expect.not.stringContaining("private diagnostic"),
    });
  }
});
