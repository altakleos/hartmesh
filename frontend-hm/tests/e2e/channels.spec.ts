import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";

const channelProviders = [
  ["buzz", "Buzz", "binding_code"],
  ["telegram", "Telegram", "deep_link"],
  ["slack", "Slack", "binding_code"],
  ["discord", "Discord", "binding_code"],
  ["feishu", "Feishu", "binding_code"],
  ["dingtalk", "DingTalk", "binding_code"],
  ["wechat", "WeChat", "binding_code"],
  ["wecom", "WeCom", "binding_code"],
] as const;

type MockChannelProvider = {
  provider: string;
  display_name: string;
  enabled: boolean;
  configured: boolean;
  connectable: boolean;
  personal_binding_enabled?: boolean;
  proactive_notifications?: boolean;
  auth_mode: string;
  connection_status: string;
  unavailable_reason?: string | null;
  credential_fields?: Array<{
    name: string;
    label: string;
    type: string;
    required: boolean;
  }>;
  credential_values?: Record<string, string>;
};

function defaultProviders(): MockChannelProvider[] {
  return channelProviders.map(([provider, displayName, authMode]) => ({
    provider,
    display_name: displayName,
    enabled: true,
    configured: true,
    connectable: true,
    auth_mode: authMode,
    connection_status: "connected",
    credential_fields: [
      {
        name: "token",
        label: "Token",
        type: "password",
        required: true,
      },
    ],
  }));
}

function mockChannelsAPI(
  page: Page,
  providers: MockChannelProvider[] = defaultProviders(),
  onSlackConnect?: () => void,
) {
  void page.route("**/api/channels/providers", (route) => {
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        enabled: true,
        providers,
      }),
    });
  });

  void page.route("**/api/channels/connections", (route) => {
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ connections: [] }),
    });
  });

  void page.route("**/api/channels/slack/connect", (route) => {
    onSlackConnect?.();
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        provider: "slack",
        mode: "binding_code",
        url: null,
        code: "abc123",
        instruction: "Send /connect abc123 to this workspace's Slack bot.",
        expires_in: 600,
      }),
    });
  });
}

test.describe("IM channels", () => {
  test("sidebar and settings expose channel connections", async ({ page }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    mockChannelsAPI(page);

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.getByText("Channels")).toBeVisible({
      timeout: 15_000,
    });
    await expect(sidebar.getByText("Buzz")).toBeVisible();
    await expect(
      sidebar.getByText("Telegram", { exact: true }).first(),
    ).toBeVisible();
    await expect(sidebar.getByText("Slack")).toBeVisible();
    await expect(sidebar.getByText("Discord")).toBeVisible();
    await expect(sidebar.getByText("Feishu")).toBeVisible();
    await expect(sidebar.getByText("DingTalk")).toBeVisible();
    await expect(sidebar.getByText("WeChat")).toBeVisible();
    await expect(sidebar.getByText("WeCom")).toBeVisible();
    await expect(
      sidebar.getByRole("button", { name: "Connected" }),
    ).toHaveCount(8);

    await sidebar.getByRole("button", { name: /Settings and more/ }).click();
    await page.getByRole("button", { name: "Settings" }).click();
    await page.getByRole("button", { name: "Channels" }).click();

    await expect(
      page.getByText("Buzz channels and direct messages"),
    ).toBeVisible();
    await expect(page.getByText("Telegram direct messages")).toBeVisible();
    await expect(page.getByText("Slack workspace messages")).toBeVisible();
    await expect(page.getByText("Discord server messages")).toBeVisible();
    await expect(page.getByText("Feishu and Lark messages")).toBeVisible();
    await expect(page.getByText("DingTalk Stream Push messages")).toBeVisible();
    await expect(page.getByText("WeChat iLink messages")).toBeVisible();
    await expect(page.getByText("WeCom messages")).toBeVisible();

    const dialog = page.getByRole("dialog", { name: "Settings" });
    await expect(dialog.getByRole("button", { name: "Modify" })).toHaveCount(8);
  });

  test("only enabled providers are shown and runtime setup stays editable", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    let slackConfigured = false;
    let submittedValues: Record<string, string> | undefined;

    void page.route("**/api/channels/providers", (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          providers: [
            {
              provider: "slack",
              display_name: "Slack",
              enabled: true,
              configured: slackConfigured,
              connectable: slackConfigured,
              auth_mode: "binding_code",
              connection_status: slackConfigured
                ? "connected"
                : "not_connected",
              credential_fields: [
                {
                  name: "bot_token",
                  label: "Bot token",
                  type: "password",
                  required: true,
                },
                {
                  name: "app_token",
                  label: "App token",
                  type: "password",
                  required: true,
                },
              ],
              credential_values: slackConfigured
                ? {
                    bot_token: "********",
                    app_token: "********",
                  }
                : {},
            },
            {
              provider: "discord",
              display_name: "Discord",
              enabled: false,
              configured: false,
              connectable: false,
              auth_mode: "binding_code",
              connection_status: "not_connected",
              credential_fields: [],
            },
          ],
        }),
      });
    });

    void page.route("**/api/channels/connections", (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ connections: [] }),
      });
    });

    void page.route("**/api/channels/slack/runtime-config", async (route) => {
      const body = route.request().postDataJSON() as {
        values: Record<string, string>;
      };
      submittedValues = body.values;
      slackConfigured = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          provider: "slack",
          display_name: "Slack",
          enabled: true,
          configured: true,
          connectable: true,
          auth_mode: "binding_code",
          connection_status: "connected",
          credential_fields: [],
          credential_values: {},
        }),
      });
    });

    void page.route("**/api/channels/slack/connect", (route) => route.abort());

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.getByText("Slack")).toBeVisible({ timeout: 15_000 });
    await expect(sidebar.getByText("Discord")).toBeHidden();
    const connectButton = sidebar
      .getByRole("listitem")
      .filter({ hasText: "Slack" })
      .getByRole("button", { name: "Connect", exact: true });
    await expect(connectButton).toBeEnabled();

    await connectButton.click();

    const setupDialog = page.getByRole("dialog", { name: "Connect Slack" });
    await expect(setupDialog).toBeVisible();
    const botTokenInput = setupDialog.getByLabel("Bot token");
    await expect(botTokenInput).toHaveAttribute("type", "text");
    await expect(botTokenInput).toHaveAttribute("autocomplete", "off");
    await expect(botTokenInput).toHaveAttribute("data-lpignore", "true");
    await expect(botTokenInput).toHaveAttribute("data-1p-ignore", "true");
    await expect(botTokenInput).toHaveCSS("-webkit-text-security", "disc");
    await setupDialog.getByLabel("Bot token").fill("xoxb-ui");
    await setupDialog.getByLabel("App token").fill("xapp-ui");
    await setupDialog.getByRole("button", { name: "Save and connect" }).click();

    await expect(setupDialog).toBeHidden();
    await expect(
      sidebar.getByRole("button", { name: "Connected" }),
    ).toBeVisible();
    await sidebar.getByRole("button", { name: "Connected" }).click();
    await expect(
      page.getByRole("dialog", { name: "Modify Slack" }),
    ).toBeVisible();
    await expect(page.getByLabel("Bot token")).toHaveValue("********");
    await expect(page.getByLabel("App token")).toHaveValue("********");
    expect(submittedValues).toEqual({
      bot_token: "xoxb-ui",
      app_token: "xapp-ui",
    });
  });

  test("configured provider connects directly with a binding-code instruction", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    let slackConnectCalls = 0;
    mockChannelsAPI(
      page,
      [
        {
          provider: "slack",
          display_name: "Slack",
          enabled: true,
          configured: true,
          connectable: true,
          auth_mode: "binding_code",
          connection_status: "not_connected",
          credential_fields: [
            {
              name: "bot_token",
              label: "Bot token",
              type: "password",
              required: true,
            },
          ],
          credential_values: { bot_token: "********" },
        },
      ],
      () => {
        slackConnectCalls += 1;
      },
    );

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.getByText("Slack")).toBeVisible({ timeout: 15_000 });
    await sidebar
      .getByRole("listitem")
      .filter({ hasText: "Slack" })
      .getByRole("button", { name: "Connect", exact: true })
      .click();

    await expect(
      page.getByText("Send /connect abc123 to this workspace's Slack bot."),
    ).toBeVisible();
    expect(slackConnectCalls).toBe(1);
    await page.keyboard.press("Escape");
    await expect(
      sidebar
        .getByRole("listitem")
        .filter({ hasText: "Slack" })
        .getByRole("button", { name: "Connect", exact: true }),
    ).toBeFocused();
  });

  test("runtime setup continues into the connect flow when a binding is still required", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    let slackConfigured = false;
    let slackConnectCalls = 0;

    void page.route("**/api/channels/providers", (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          providers: [
            {
              provider: "slack",
              display_name: "Slack",
              enabled: true,
              configured: slackConfigured,
              connectable: slackConfigured,
              auth_mode: "binding_code",
              connection_status: "not_connected",
              credential_fields: [
                {
                  name: "bot_token",
                  label: "Bot token",
                  type: "password",
                  required: true,
                },
              ],
              credential_values: {},
            },
          ],
        }),
      });
    });

    void page.route("**/api/channels/connections", (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ connections: [] }),
      });
    });

    void page.route("**/api/channels/slack/runtime-config", (route) => {
      slackConfigured = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          provider: "slack",
          display_name: "Slack",
          enabled: true,
          configured: true,
          connectable: true,
          auth_mode: "binding_code",
          connection_status: "not_connected",
          credential_fields: [],
          credential_values: {},
        }),
      });
    });

    void page.route("**/api/channels/slack/connect", (route) => {
      slackConnectCalls += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          provider: "slack",
          mode: "binding_code",
          url: null,
          code: "abc123",
          instruction: "Send /connect abc123 to this workspace's Slack bot.",
          expires_in: 600,
        }),
      });
    });

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.getByText("Slack")).toBeVisible({ timeout: 15_000 });
    await sidebar
      .getByRole("listitem")
      .filter({ hasText: "Slack" })
      .getByRole("button", { name: "Connect", exact: true })
      .click();

    const setupDialog = page.getByRole("dialog", { name: "Connect Slack" });
    await expect(setupDialog).toBeVisible();
    await setupDialog.getByLabel("Bot token").fill("xoxb-ui");
    await setupDialog.getByRole("button", { name: "Save and connect" }).click();

    await expect(setupDialog).toBeHidden();
    await expect(
      page.getByText("Send /connect abc123 to this workspace's Slack bot."),
    ).toBeVisible();
    expect(slackConnectCalls).toBe(1);
  });

  test("runtime setup dialog prefills editable credential values", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    mockChannelsAPI(page, [
      {
        provider: "feishu",
        display_name: "Feishu",
        enabled: true,
        configured: true,
        connectable: true,
        auth_mode: "binding_code",
        connection_status: "connected",
        credential_fields: [
          {
            name: "app_id",
            label: "App ID",
            type: "text",
            required: true,
          },
          {
            name: "app_secret",
            label: "App secret",
            type: "password",
            required: true,
          },
        ],
        credential_values: {
          app_id: "cli_feishu_app",
          app_secret: "********",
        },
      },
    ]);

    await page.goto("/workspace/chats/new");

    const sidebar = page.locator("[data-sidebar='sidebar']");
    await expect(sidebar.getByText("Feishu")).toBeVisible({ timeout: 15_000 });
    await sidebar.getByRole("button", { name: "Connected" }).click();

    const setupDialog = page.getByRole("dialog", { name: "Modify Feishu" });
    await expect(setupDialog).toBeVisible();
    await expect(setupDialog.getByLabel("App ID")).toHaveValue(
      "cli_feishu_app",
    );
    await expect(setupDialog.getByLabel("App secret")).toHaveValue("********");
  });
});

for (const administrator of [false, true]) {
  test(`@phone personal unlink and provider shutdown for ${administrator ? "an administrator" : "a member"}`, async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    const provider = defaultProviders().find(
      (item) => item.provider === "slack",
    )!;
    mockChannelsAPI(page, [provider]);
    if (!administrator)
      await page.route("**/api/v1/auth/me", (route) =>
        route.fulfill({
          json: {
            id: "member",
            email: "member@example.test",
            system_role: "user",
            needs_setup: false,
          },
        }),
      );
    const removed: string[] = [];
    const accounts = ["North", "South", "Former"].map((name) => ({
      id: name,
      provider: "slack",
      status: name === "Former" ? "revoked" : "connected",
      workspace_name: name,
      external_account_name: "Lee",
      metadata: {},
      scopes: [],
    }));
    await page.route("**/api/channels/connections", (route) =>
      route.fulfill({
        json: {
          connections: accounts.filter((row) => !removed.includes(row.id)),
        },
      }),
    );
    await page.route("**/api/channels/connections/*", (route) => {
      expect(route.request().method()).toBe("DELETE");
      expect(
        route.request().headers()["x-hartmesh-channel-action"],
      ).toBeUndefined();
      removed.push(route.request().url().split("/").at(-1)!);
      return route.fulfill({ status: 204 });
    });
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const actions: (string | undefined)[] = [];
    await page.route("**/api/channels/slack/runtime-config", async (route) => {
      expect(route.request().method()).toBe("DELETE");
      actions.push(route.request().headers()["x-hartmesh-channel-action"]);
      if (actions.length === 1) {
        await pending;
        return route.fulfill({ status: 503, json: {} });
      }
      removed.push("all");
      provider.configured = false;
      provider.connection_status = "not_connected";
      accounts.length = 0;
      return route.fulfill({ json: provider });
    });
    await page.goto("/workspace?settings=channels");
    const unlink = page.getByRole("button", { name: /Disconnect.*North/ });
    await expect(unlink).toBeVisible({ timeout: 15000 });
    await expect(
      page.getByRole("button", { name: /Disconnect.*Former/ }),
    ).toHaveCount(0);
    const disable = page.getByRole("button", {
      name: "Turn off Slack for everyone",
      exact: true,
    });
    await expect(disable).toHaveCount(administrator ? 1 : 0);
    await expect(
      page.getByRole("button", { name: "Modify", exact: true }),
    ).toHaveCount(administrator ? 1 : 0);
    await unlink.click();
    await expect(unlink).toBeHidden();
    await expect(
      page.getByRole("button", { name: /Disconnect.*South/ }),
    ).toBeVisible();
    expect(removed).toEqual(["North"]);
    if (!administrator) return;
    await disable.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", {
      name: "Turn off Slack for everyone?",
    });
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(disable).toBeFocused();
    expect(removed).toEqual(["North"]);
    expect(actions).toEqual([]);
    await disable.click();
    const submit = dialog.getByRole("button", {
      name: "Turn off Slack for everyone",
    });
    const cancel = dialog.getByRole("button", { name: "Cancel" });
    await submit.click();
    try {
      await expect.poll(() => actions.length).toBe(1);
      await expect(cancel).toBeDisabled();
      await expect(submit).toBeDisabled();
      await expect(dialog.getByRole("status")).toBeFocused();
      await page.keyboard.press("Enter");
      await page.keyboard.press("Escape");
      await page.mouse.click(2, 2);
      await expect(dialog).toBeVisible();
      expect(actions).toEqual(["disable-for-everyone"]);
    } finally {
      release();
    }
    await expect(dialog.getByRole("alert")).toBeFocused();
    await expect(cancel).toBeEnabled();
    await cancel.click();
    await expect(disable).toBeFocused();
    await disable.click();
    await submit.click();
    await expect(dialog).toBeHidden();
    expect(actions).toEqual(["disable-for-everyone", "disable-for-everyone"]);
    await expect(
      page.getByRole("heading", { name: "Channels", exact: true }).last(),
    ).toBeFocused();
    await expect(
      page.getByRole("button", { name: /Disconnect.*South/ }),
    ).toHaveCount(0);
    expect(removed).toEqual(["North", "all"]);
  });
}

test("@phone an existing workspace does not confirm a new binding", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  const provider = defaultProviders().find(
    (item) => item.provider === "slack",
  )!;
  mockChannelsAPI(page, [{ ...provider, personal_binding_enabled: true }]);
  let accepted = false;
  await page.route("**/api/channels/connections", (route) =>
    route.fulfill({
      json: {
        connections: (accepted ? ["North", "South"] : ["North"]).map((id) => ({
          provider: "slack",
          id,
          status: "connected",
          workspace_name: id,
          external_account_name: "Lee",
          scopes: [],
          metadata: {},
        })),
      },
    }),
  );
  await page.route("**/api/channels/slack/connect", (route) =>
    route.fulfill({
      json: {
        provider: "slack",
        mode: "binding_code",
        code: "test-code",
        instruction: "Send /connect test-code",
        attempt_id: "this-attempt",
        expires_in: 300,
      },
    }),
  );
  const receipt = "**/api/channels/slack/connect/this-attempt";
  await page.route(receipt, (route) =>
    route.fulfill({ json: { connection_id: "South" } }),
  );
  await page.goto("/workspace?settings=channels");
  const start = page.getByRole("button", { name: "Connect another account" });
  await expect(start).toBeVisible({ timeout: 15000 });
  await start.scrollIntoViewIfNeeded();
  const size = await start.boundingBox();
  expect(size!.height).toBeGreaterThanOrEqual(
    page.viewportSize()!.width < 768 ? 44 : 32,
  );
  expect(size!.x + size!.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  const first = page.waitForResponse(receipt);
  await start.click();
  const dialog = page.getByRole("dialog", {
    name: "Connect your Slack account",
  });
  await first;
  await expect(dialog).toContainText("Send /connect test-code");
  accepted = true;
  await expect(dialog.getByRole("status")).toHaveText("Connected", {
    timeout: 10000,
  });
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(start).toBeFocused();
  await expect(
    page.getByRole("button", { name: /Disconnect.*South/ }),
  ).toBeVisible();
});

test("@phone only a revoked local notification binding offers recovery", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  const providers = defaultProviders().map((provider) => ({
    ...provider,
    personal_binding_enabled: false,
    proactive_notifications: provider.provider !== "discord",
    connectable: provider.provider !== "feishu",
  }));
  mockChannelsAPI(page, providers);
  const accounts = ["wechat", "discord", "feishu", "slack"].map((provider) => ({
    id: provider,
    provider,
    status: "revoked",
    metadata: {},
    scopes: [],
  }));
  accounts.push({ ...accounts[3]!, id: "active", status: "connected" });
  await page.route("**/api/channels/connections", (route) =>
    route.fulfill({ json: { connections: accounts } }),
  );
  await page.route("**/api/channels/wechat/connect", (route) =>
    route.fulfill({
      json: {
        provider: "wechat",
        mode: "binding_code",
        code: "again",
        instruction: "Send /connect again",
        attempt_id: "recovery",
        expires_in: 60,
      },
    }),
  );
  await page.route("**/api/channels/wechat/connect/recovery", (route) => {
    accounts[0]!.status = "connected";
    return route.fulfill({ json: { connection_id: "wechat" } });
  });
  await page.goto("/workspace?settings=channels");
  const panel = page.getByRole("region", { name: "WeChat" });
  const recovery = page.getByRole("button", {
    name: "Reconnect for notifications",
  });
  await expect(recovery).toHaveCount(1, { timeout: 15000 });
  await panel
    .getByRole("button", { name: "Reconnect for notifications" })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Connect your WeChat account",
  });
  await expect(dialog.getByRole("status")).toHaveText("Connected", {
    timeout: 10000,
  });
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(recovery).toHaveCount(0);
  await expect(
    panel.getByRole("button", { name: /^Disconnect/ }),
  ).toBeVisible();
});

test("@phone a lost shutdown reply checks both lists before allowing another action", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  const provider = defaultProviders()[2]!;
  mockChannelsAPI(page, [provider]);
  const requests: string[] = [];
  let release!: () => void;
  const checking = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/channels/providers", (route) => {
    if (requests.length) requests.push("providers");
    return route.fulfill({ json: { enabled: true, providers: [provider] } });
  });
  await page.route("**/api/channels/connections", async (route) => {
    if (requests.length) {
      requests.push("accounts");
      await checking;
    }
    return route.fulfill({
      json: {
        connections: provider.configured
          ? [{ id: "North", status: "connected", provider: "slack" }]
          : [],
      },
    });
  });
  await page.route("**/api/channels/slack/runtime-config", (route) => {
    requests.push(route.request().method());
    provider.configured = false;
    provider.connectable = false;
    provider.connection_status = "not_connected";
    return route.abort();
  });
  await page.goto("/workspace?settings=channels");
  const name = "Turn off Slack for everyone";
  await page.getByRole("button", { name }).click();
  const dialog = page.getByRole("dialog", { name: name + "?" });
  await dialog.getByRole("button", { name }).click();
  try {
    await expect
      .poll(() => requests.slice().sort())
      .toEqual(["DELETE", "accounts", "providers"]);
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
  } finally {
    release();
  }
  await expect(dialog.getByRole("alert")).toBeFocused();
  await expect(dialog.getByRole("button", { name })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Disconnect.*North/ }),
  ).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Slack" })).toContainText(
    "Not configured",
  );
  expect(requests.filter((x) => x === "DELETE")).toHaveLength(1);
});

test("@phone a stalled shutdown has a deadline and never retries automatically", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  mockChannelsAPI(page, [defaultProviders()[2]!]);
  let attempts = 0;
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/channels/slack/runtime-config", async (route) => {
    attempts++;
    await hold;
    return route.fulfill({ status: 503, json: {} });
  });
  await page.goto("/workspace?settings=channels");
  const name = "Turn off Slack for everyone";
  const opener = page.getByRole("button", { name });
  await opener.click();
  await page.clock.install();
  const dialog = page.getByRole("dialog", { name: name + "?" });
  await dialog.getByRole("button", { name }).click();
  try {
    await expect.poll(() => attempts).toBe(1);
    await page.clock.fastForward(25_000);
    await expect(dialog.getByRole("alert")).toBeFocused();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(opener).toBeFocused();
    expect(attempts).toBe(1);
  } finally {
    release();
  }
});

for (const [status, guidance] of [
  [400, /check the values/i],
  [503, /credential storage/i],
  [500, /Channel connections are unavailable/i],
] as const) {
  test(`@phone channel setup explains ${status} without discarding input`, async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    mockChannelsAPI(page, [defaultProviders()[2]!]);
    await page.route("**/api/channels/slack/runtime-config", (route) =>
      route.fulfill({
        status,
        json: { detail: "sensitive details" },
      }),
    );
    await page.goto("/workspace?settings=channels");
    await page.getByRole("button", { name: "Modify", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Modify Slack" });
    const token = dialog.getByLabel("Token");
    await token.fill("test-secret");
    await dialog.getByRole("button", { name: "Save changes" }).click();
    await expect(dialog.getByRole("alert")).toContainText(guidance);
    await expect(dialog.getByRole("alert")).toBeFocused();
    await expect(token).toHaveValue("test-secret");
    await expect(page.getByText(/sensitive details/)).toHaveCount(0);
  });
}

for (const [status, guidance] of [
  [409, /reload Settings/i],
  [429, /use an existing code/i],
  [500, /Channel connections are unavailable/i],
] as const) {
  test(`@phone channel code request explains ${status} safely`, async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { telegram: { enabled: true, bots: "ready" } },
    });
    mockChannelsAPI(page, [
      { ...defaultProviders()[2]!, connection_status: "not_connected" },
    ]);
    await page.route("**/api/channels/slack/connect", (route) =>
      route.fulfill({ status, json: { detail: "sensitive details" } }),
    );
    await page.goto("/workspace?settings=channels");
    const region = page.getByRole("region", { name: "Slack" });
    await region.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(page.getByText(guidance).first()).toBeVisible();
    await expect(page.getByText(/sensitive details/)).toHaveCount(0);
  });
}

test("the sidebar serializes requests sharing one code dialog", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  mockChannelsAPI(
    page,
    defaultProviders()
      .slice(2, 4)
      .map((p) => ({ ...p, connection_status: "not_connected" })),
  );
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/channels/slack/connect", async (route) => {
    await hold;
    return route.fulfill({
      json: {
        provider: "slack",
        mode: "binding_code",
        instruction: "Use this Slack code",
        expires_in: 600,
      },
    });
  });
  await page.goto("/workspace/chats/new");
  const sidebar = page.locator("[data-sidebar='sidebar']");
  const button = (label: string) =>
    sidebar
      .getByRole("listitem")
      .filter({ hasText: label })
      .getByRole("button", { name: "Connect", exact: true });
  await button("Slack").click();
  try {
    await expect(button("Discord")).toBeDisabled();
  } finally {
    release();
  }
  const dialog = page.getByRole("dialog", {
    name: "Connect your Slack account",
  });
  await expect(dialog).toContainText("Use this Slack code");
  await page.keyboard.press("Escape");
  await expect(button("Slack")).toBeFocused();
  await expect(button("Discord")).toBeEnabled();
});

test("@phone same-name accounts identify which workspace will be disconnected", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready" } },
  });
  mockChannelsAPI(page, [defaultProviders()[3]!]);
  const ids = ["300000000000000001", "300000000000000002"];
  const removed: string[] = [];
  await page.route("**/api/channels/connections", (route) =>
    route.fulfill({
      json: {
        connections: ids
          .map((workspace_id, index) => ({
            provider: "discord",
            id: "account-" + index,
            status: "connected",
            external_account_name: "Lee",
            workspace_name: "North",
            workspace_id,
          }))
          .filter((row) => !removed.includes(row.id)),
      },
    }),
  );
  await page.route("**/api/channels/connections/*", (route) => {
    removed.push(route.request().url().split("/").at(-1)!);
    return route.fulfill({ status: 204 });
  });
  await page.goto("/workspace?settings=channels");
  const region = page.getByRole("region", { name: "Discord" });
  for (const id of ids)
    await expect(region.getByText(new RegExp(id))).toBeVisible();
  expect(
    await region.evaluate((el) => el.scrollWidth - el.clientWidth),
  ).toBeLessThanOrEqual(1);
  await region
    .getByRole("button", { name: /Disconnect.*300000000000000002/ })
    .click();
  await expect(region.getByRole("button", { name: /Disconnect/ })).toHaveCount(
    1,
  );
  expect(removed).toEqual(["account-1"]);
});
test("channel labels @phone a failed list refresh preserves the open shutdown result", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: {
      telegram: { enabled: false, bots: "unavailable", reason: "off" },
    },
  });
  const provider = defaultProviders().find(
    (item) => item.provider === "slack",
  )!;
  let changed = false;
  await page.route("**/api/channels/providers", (route) =>
    changed
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({ json: { enabled: true, providers: [provider] } }),
  );
  await page.route("**/api/channels/slack/runtime-config", (route) => {
    changed = true;
    return route.abort();
  });
  await page.goto("/workspace/chats/new?settings=channels");
  const name = "Turn off Slack for everyone";
  const button = page.getByRole("button", { name, exact: true });
  await expectPressableTarget(button, 36);
  await pressControl(page, button);
  const confirm = page.getByRole("dialog", { name: name + "?" });
  await pressControl(page, confirm.getByRole("button", { name }));
  await expect(confirm.getByRole("alert")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(confirm).toBeHidden();
  await expect(
    page.getByRole("heading", { name: "Channels", exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Slack" })).toHaveCount(0);
  await expect(
    (page.viewportSize()?.width ?? 0) >= 768
      ? page
          .getByRole("navigation", { name: "Sections of Settings" })
          .getByRole("button", { name: "Telegram" })
      : page.getByRole("heading", { name: "Telegram", exact: true }).first(),
  ).toBeFocused();
});

test("channel labels @phone closing an expired code returns to Settings after a failed refresh", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: {
      telegram: { enabled: false, bots: "unavailable", reason: "off" },
    },
  });
  const provider = defaultProviders().find(
    (item) => item.provider === "slack",
  )!;
  let expired = false;
  await page.route("**/api/channels/providers", (route) =>
    expired
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({
          json: {
            enabled: true,
            providers: [{ ...provider, connection_status: "not_connected" }],
          },
        }),
  );
  await page.route("**/api/channels/slack/connect", (route) => {
    expired = true;
    return route.fulfill({
      json: {
        provider: "slack",
        mode: "binding_code",
        instruction: "Use this temporary code",
        expires_in: 1,
      },
    });
  });
  await page.goto("/workspace/chats/new?settings=channels");
  const card = page.getByRole("region", { name: "Slack" });
  const button = card.getByRole("button", { name: "Connect", exact: true });
  await expectPressableTarget(button, 36);
  await pressControl(page, button);
  const dialog = page.getByRole("dialog", {
    name: "Connect your Slack account",
  });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("Could not confirm", { timeout: 15000 });
  await expect(page.locator('section[aria-label="Slack"]')).toBeHidden({
    timeout: 15000,
  });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(
    (page.viewportSize()?.width ?? 0) >= 768
      ? page
          .getByRole("navigation", { name: "Sections of Settings" })
          .getByRole("button", { name: "Telegram" })
      : page.getByRole("heading", { name: "Telegram", exact: true }).first(),
  ).toBeFocused();
});
