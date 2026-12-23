import { test, expect, type Page, type Route } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";
import {
  expectPressableTarget,
  pressConfirm,
  pressControl,
} from "./utils/pressable-target";
const url = "/workspace/chats/new?settings=channels";
const code = "Ab_-0123456789abcdefgh";
function account(id = "first", name = "Morgan Lee") {
  return {
    id,
    provider: "slack",
    status: "connected",
    external_account_name: name,
    external_account_id: "private-number",
    workspace_name: "Birch Studio",
    connected_at: "2026-12-03T12:00:00Z",
  };
}
async function prepare(
  page: Page,
  admin: boolean,
  zh: boolean,
  telegram = true,
) {
  const p = {
    provider: "slack",
    display_name: "Slack",
    enabled: true,
    configured: true,
    running: true,
    connectable: true,
    connected_count: 4,
    credential_fields: [
      {
        name: "bot_token",
        type: "password",
        label: "Bot token",
        required: true,
      },
    ],
    credential_values: { bot_token: "********" },
  };
  const state = {
    admin,
    p,
    rows: [] as ReturnType<typeof account>[],
    issued: 0,
    expired: false,
    confirmed: false,
    refusal: 0,
    reads: 0,
  };
  mockLangGraphAPI(page, {
    features: telegram ? { telegram: { enabled: true, bots: "ready" } } : {},
  });
  await page.addInitScript(
    (value) => {
      document.cookie = "locale=" + value + "; path=/";
    },
    zh ? "zh-CN" : "en-US",
  );
  await page.route("**/api/v1/auth/me", (r) =>
    r.fulfill({
      json: {
        id: state.admin ? "default" : "member",
        email: "person@example.test",
        system_role: state.admin ? "admin" : "user",
        needs_setup: false,
      },
    }),
  );
  await page.route("**/api/telegram-bots/admin/summary", (r) =>
    r.fulfill({
      status: state.admin ? 200 : 403,
      json: {
        switched_on: true,
        enabled: true,
        reason: null,
        bots: 1,
        people: 1,
        polling: 1,
        failing: 0,
        held: 0,
        limits: { per_person: 10, deployment: 100 },
        voice: "unavailable",
        voice_provider: null,
      },
    }),
  );
  await page.route("**/api/channels/providers", (r) =>
    r.fulfill({ json: { enabled: true, providers: [p] } }),
  );
  await page.route("**/api/channels/connections", (r) => {
    state.reads++;
    return r.fulfill({ json: { connections: state.rows } });
  });
  await page.route("**/api/channels/slack/connect", (r) => {
    state.issued++;
    return state.refusal
      ? r.fulfill({
          status: state.refusal,
          headers: { "X-First-Code-Expires-At": "2026-12-20T00:00:00Z" },
          json: { detail: "hidden diagnostic" },
        })
      : r.fulfill({
          json: {
            provider: "slack",
            mode: "binding_code",
            code,
            attempt_id: "receipt",
            expires_in: state.expired ? 1 : 600,
          },
        });
  });
  await page.route("**/api/channels/slack/connect/receipt", (r) =>
    r.fulfill({ json: { connection_id: state.confirmed ? "first" : null } }),
  );
  return state;
}
for (const [admin, linked] of [
  [true, true],
  [false, true],
  [false, false],
  [true, false],
] as const) {
  test(`@workspace-smoke directory error retains known accounts ${admin} ${linked}`, async ({
    page,
  }) => {
    const state = await prepare(page, admin, false, false);
    if (linked) state.rows.push(account());
    let failed = true;
    await page.route("**/api/channels/providers", (route) =>
      failed ? route.fulfill({ status: 500, json: {} }) : route.fallback(),
    );
    await page.goto(url);
    const panel = page.getByRole("dialog").first();
    await expect(panel.getByText(/The apps could not be loaded/)).toBeVisible();
    if (admin)
      await expect(panel.getByText("Apps for the company")).toBeVisible();
    if (linked) {
      const slack = panel.getByRole("button", {
        name: /Slack.*1 account connected/,
      });
      await expect(slack).toBeVisible();
      await pressControl(page, slack);
      await expect(panel.getByText("Your accounts")).toBeVisible();
      await expect(
        panel.getByRole("button", { name: "Disconnect" }),
      ).toBeVisible();
    }
    await expect(panel).not.toContainText(
      /No longer offered|Your account stays connected|None switched on|None set up|Connect IM accounts|Channel connections are unavailable/,
    );
    failed = false;
    await pressControl(page, panel.getByRole("button", { name: "Try again" }));
    await expect(panel.getByText(/The apps could not be loaded/)).toHaveCount(
      0,
    );
    await expect(
      panel.getByText("Slack", { exact: true }).first(),
    ).toBeVisible();
  });
}
for (const admin of [true, false])
  for (const zh of [true, false]) {
    test(`@workspace-smoke empty directory ${admin} ${zh}`, async ({
      page,
    }) => {
      await prepare(page, admin, zh, false);
      await page.route("**/api/channels/providers", (r) =>
        r.fulfill({ json: { enabled: false, providers: [] } }),
      );
      await page.goto(url);
      await expect(
        page.getByText(
          zh
            ? "这里暂无可用的聊天应用。"
            : "No chat apps are available here yet.",
        ),
      ).toBeVisible();
    });
  }
for (const zh of [false, true]) {
  test(`@workspace-smoke shared apps personal binding, return, refusal and disconnect ${zh}`, async ({
    page,
  }) => {
    const s = await prepare(page, false, zh);
    await page.goto(url);
    const panel = page.getByRole("dialog").first();
    const button = (name: string) =>
      panel.getByRole("button", { name, exact: true });
    await expect(
      panel.getByRole("button", { name: /Apps for the company|公司的应用/ }),
    ).toHaveCount(0);
    await pressControl(page, panel.getByRole("button", { name: /^Slack/ }));
    const connect = button(zh ? "连接 Slack" : "Connect Slack");
    await expectPressableTarget(
      connect,
      page.viewportSize()!.width < 768 ? 44 : 36,
    );
    await pressControl(page, connect);
    await expect(panel.getByText("connect " + code)).toBeVisible();
    await page.goBack();
    await pressControl(
      page,
      button(zh ? "等待你的消息" : "Waiting for your message"),
    );
    await page.reload();
    await expect(panel.getByText("connect " + code)).toBeVisible();
    expect(s.issued).toBe(1);
    s.rows.push(account());
    s.confirmed = true;
    await page.reload();
    await expect(
      panel.getByRole("status").filter({
        hasText: zh ? "已连接：Morgan Lee。" : "Connected: Morgan Lee.",
      }),
    ).toBeVisible();
    const oldDocument = await page.evaluate(() => performance.timeOrigin);
    const restored = page.waitForResponse("**/api/v1/auth/me");
    await pressControl(page, button(zh ? "完成" : "Done"));
    await page.waitForURL((u) => u.searchParams.get("chat_app") === "slack");
    await page.waitForFunction(
      (old) => performance.timeOrigin !== old,
      oldDocument,
    );
    await page.waitForLoadState("load");
    await (await restored).finished();
    if ((page.viewportSize()?.width ?? 0) >= 768) {
      await expect(panel.getByTitle("person@example.test")).toBeVisible();
    }
    const disconnect = zh ? "断开连接" : "Disconnect";
    const remove = button(disconnect);
    await pressControl(page, remove);
    const question = page.getByRole("dialog").last();
    await expect(question.getByText(/Birch Studio ·/).first()).toHaveCSS(
      "display",
      "block",
    );
    await pressControl(
      page,
      question.getByRole("button", { name: zh ? "取消" : "Cancel" }),
    );
    await expect(remove).toBeFocused();
    let denied = true;
    await page.route("**/api/channels/connections/first", (r) => {
      if (denied) return r.fulfill({ status: 403, json: {} });
      s.rows = [];
      return r.abort();
    });
    await pressControl(page, remove);
    const reads = s.reads;
    await pressConfirm(
      page,
      question.getByRole("button", { name: disconnect, exact: true }),
    );
    await expect(question.getByRole("alert")).toBeVisible();
    expect(s.reads).toBeGreaterThan(reads);
    denied = false;
    await pressControl(
      page,
      question.getByRole("button", { name: zh ? "重试" : "Try again" }),
    );
    await expect(
      panel.getByText(
        zh ? "Morgan Lee 已断开连接。" : "Morgan Lee is disconnected.",
      ),
    ).toBeVisible();
    await expect(
      panel.getByRole("heading", { name: "Slack", exact: true }),
    ).toBeFocused();
  });
  test(`@workspace-smoke company keys and shutdown ${zh}`, async ({ page }) => {
    const s = await prepare(page, true, zh);
    Object.assign(s.p, { unverified: true });
    await page.goto(url);
    const button = (name: string | RegExp) =>
      page.getByRole("dialog").last().getByRole("button", { name });
    await expect(button(/Apps for the company|公司的应用/)).toContainText(
      zh ? "已开启 2 项，共 2 项" : "2 of 2 switched on",
    );
    await pressControl(page, button(/Apps for the company|公司的应用/));
    await expect(
      page.getByText(zh ? "尚未测试" : "Not tested yet", { exact: true }),
    ).toBeVisible();
    await pressControl(
      page,
      button(zh ? "更改设置：Slack" : "Change setup: Slack"),
    );
    const input = page.getByLabel(zh ? "机器人令牌" : "Bot token");
    await expect(input).toHaveValue("");
    await input.fill("sample-value");
    let hold!: () => void;
    const wait = new Promise<void>((resolve) => {
      hold = resolve;
    });
    await page.route("**/api/channels/slack/runtime-config", async (r) => {
      if (r.request().method() === "DELETE") {
        s.p.configured = false;
        s.p.running = false;
        s.p.connected_count = 0;
        return r.abort();
      }
      await wait;
      return r.fulfill({ status: 400, json: {} });
    });
    await pressControl(page, button(zh ? "保存" : "Save"));
    await expect(input).toHaveAttribute("readonly", "");
    hold();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(input).toHaveValue("sample-value");
    await expect(page.getByRole("alert")).toContainText(
      zh ? "未能使用" : "did not start",
    );
    const listUnavailable = (route: Route) =>
      route.fulfill({ status: 500, json: {} });
    await page.route("**/api/channels/providers", listUnavailable);
    await page.route(
      "**/api/channels/slack/runtime-config",
      (r) => r.fulfill({ status: 424, json: {} }),
      { times: 1 },
    );
    await pressControl(page, button(zh ? "保存" : "Save"));
    await expect(page.getByRole("alert").last()).toContainText(
      zh
        ? "无法连接 Slack，密钥未保存。请重试。"
        : "Slack could not be reached, so the keys were not saved. Try again.",
    );
    await expect(input).toHaveValue("sample-value");
    await page.evaluate(() => {
      window.dispatchEvent(new Event("offline"));
      window.dispatchEvent(new Event("online"));
    });
    await expect(input).toHaveValue("sample-value");
    // Escape leads one page back, to the list, which offers another read.
    await page.keyboard.press("Escape");
    const unavailable = page.getByText(
      zh ? "无法加载应用。" : "The apps could not be loaded.",
    );
    await expect(unavailable).toBeAttached();
    await page.unroute("**/api/channels/providers", listUnavailable);
    await pressControl(page, button(zh ? "重试" : "Try again"));
    await expect(unavailable).not.toBeAttached();
    const remove = zh ? "移除密钥" : "Remove the keys";
    await pressControl(
      page,
      button(zh ? "更改设置：Slack" : "Change setup: Slack"),
    );
    await pressControl(page, button(remove));
    await expect(
      page.getByText(/all 4 connected accounts|已连接的 4 个账号/),
    ).toBeVisible();
    await pressConfirm(page, button(remove));
    await expect(
      page.getByText(
        zh
          ? "Slack 的密钥已移除，所有账号均已断开连接。"
          : "The Slack keys are removed, and every account is disconnected.",
      ),
    ).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(1);
    await expect(
      page.getByRole("heading", {
        name: zh ? "公司的应用" : "Apps for the company",
      }),
    ).toBeFocused();
    await expect(
      page.getByText(zh ? "未设置" : "Not set up", { exact: true }),
    ).toBeVisible();
  });
}
for (const zh of [false, true]) {
  test(`@workspace-smoke connect retries, expiry and identity ${zh}`, async ({
    page,
  }) => {
    const s = await prepare(page, true, zh);
    const panel = page.getByRole("dialog");
    const button = (name: string) =>
      panel.getByRole("button", { name, exact: true });
    await page.goto(url + "&chat_app=slack");
    s.refusal = 409;
    await pressControl(page, button(zh ? "连接 Slack" : "Connect Slack"));
    await expect(
      panel.getByText(/刚刚发生了更改|changed a moment/),
    ).toBeVisible();
    s.refusal = 429;
    await pressControl(page, button(zh ? "重试" : "Try again"));
    await expect(
      panel.getByText(/等待中的验证码|Too many codes/),
    ).toBeVisible();
    await expect(panel).not.toContainText("hidden diagnostic");
    s.refusal = 0;
    s.expired = true;
    const before = s.reads;
    // A short window shows the longer reason and not the button under it.
    await button(zh ? "重试" : "Try again").scrollIntoViewIfNeeded();
    await pressControl(page, button(zh ? "重试" : "Try again"));
    await expect(
      panel.getByText(/Nothing was connected|未连接任何账号/),
    ).toBeVisible();
    expect(s.reads).toBeGreaterThan(before);
    s.expired = false;
    await pressControl(page, button(zh ? "获取新验证码" : "Get a new code"));
    await expect(panel.getByText("connect " + code)).toBeVisible();
    s.admin = false;
    await page.reload();
    await expect(button(zh ? "连接 Slack" : "Connect Slack")).toBeVisible();
    await expect(panel).not.toContainText(code);
  });
  test(`@workspace-smoke accounts in a stopped app ${zh}`, async ({ page }) => {
    const s = await prepare(page, false, zh);
    s.p.running = false;
    s.p.connectable = false;
    s.rows.push(
      account(),
      account("second"),
      account("third", ""),
      account("long", "林".repeat(80)),
    );
    await page.goto(url + "&chat_app=slack");
    const panel = page.getByRole("dialog");
    await expect(
      panel.getByText(/Ask an administrator|请咨询管理员/),
    ).toBeVisible();
    await expect(panel.getByText("Morgan Lee")).toHaveCount(2);
    await expect(
      panel.getByText(zh ? "Slack 账号" : "Slack account"),
    ).toBeVisible();
    await expect(
      panel.getByText("private-number", { exact: false }).first(),
    ).toBeHidden();
    for (const [width, height] of [
      [320, 568],
      [640, 400],
    ] as const) {
      await page.setViewportSize({ width, height });
      const actions = panel.getByRole("button", {
        name: zh ? "断开连接" : "Disconnect",
        exact: true,
      });
      await expect(actions).toHaveCount(4);
      await expect(
        panel.getByRole("button", {
          name: /Remove the keys|移除密钥|Change setup|更改设置|Connect Slack|连接 Slack/,
        }),
      ).toHaveCount(0);
      for (const a of await actions.all()) await expectPressableTarget(a, 36);
      expect(
        await panel.evaluate((e) => e.scrollWidth - e.clientWidth),
      ).toBeLessThanOrEqual(1);
    }
  });
}
test("@workspace-smoke leaving during a delayed request never opens another layer", async ({
  page,
}) => {
  await prepare(page, true, false);
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/channels/slack/connect", async (r) => {
    await hold;
    await r.fallback();
  });
  await page.goto(url);
  const panel = page.getByRole("dialog");
  await pressControl(page, panel.getByRole("button", { name: /^Slack/ }));
  const pending = page.waitForRequest("**/api/channels/slack/connect");
  await pressControl(
    page,
    panel.getByRole("button", { name: "Connect Slack" }),
  );
  await pending;
  await page.goBack();
  const row = panel.getByRole("button", { name: /^Slack/ });
  await expect(row).toBeVisible();
  const response = page.waitForResponse("**/api/channels/slack/connect");
  release();
  await (await response).finished();
  await pressControl(page, row);
  await expect(
    panel.getByRole("button", { name: "Connect Slack" }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => sessionStorage.getItem("pendingChatCodes")),
  ).toBeNull();
});
test("@workspace-smoke a withdrawn app only offers to remove a personal link", async ({
  page,
}) => {
  const s = await prepare(page, false, false);
  s.rows = [account()];
  await page.route("**/api/channels/providers", (r) =>
    r.fulfill({
      json: {
        enabled: true,
        providers: s.rows.length
          ? [
              {
                ...s.p,
                enabled: false,
                withdrawn: true,
                configured: false,
                running: false,
              },
            ]
          : [],
      },
    }),
  );
  await page.route("**/api/channels/connections/first", (r) => {
    s.rows = [];
    return r.fulfill({ status: 204 });
  });
  await page.goto(url);
  const panel = page.getByRole("dialog");
  await pressControl(
    page,
    panel.getByRole("button", { name: /Slack.*No longer offered/ }),
  );
  await expect(
    panel.getByRole("button", {
      name: /Connect another|Connect Slack|Remove the keys|[Ss]et ?up/,
    }),
  ).toHaveCount(0);
  const remove = () =>
    panel.last().getByRole("button", { name: "Disconnect", exact: true });
  await pressControl(page, remove());
  await expect(
    page.getByRole("dialog", { name: "Disconnect this Slack account?" }),
  ).toBeVisible();
  await pressConfirm(page, remove());
  await expect(panel.getByText("Morgan Lee is disconnected.")).toBeVisible();
  await expect(remove()).toHaveCount(0);
});
test("@workspace-smoke a refused removal of the keys rechecks the count before a retry", async ({
  page,
}) => {
  const s = await prepare(page, true, false);
  await page.route("**/api/channels/slack/runtime-config", (r) => {
    s.p.connected_count = 3;
    return r.fulfill({ status: 409, json: {} });
  });
  await page.goto(url + "&chat_app=company/slack");
  const dialog = page.getByRole("dialog").last();
  const button = () =>
    dialog.getByRole("button", { name: "Remove the keys", exact: true });
  await pressControl(
    page,
    dialog.getByRole("button", { name: "Change setup: Slack" }),
  );
  await pressControl(page, button());
  await expect(dialog.getByText(/all 4 connected accounts/)).toBeVisible();
  await pressConfirm(page, button());
  await expect(dialog.getByText(/could not be removed/)).toBeVisible();
  await expect(dialog.getByText(/all 3 connected accounts/)).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Try again" })).toBeVisible();
  await page.goBack();
  await expect(button()).toBeFocused();
});
test("@workspace-smoke a named group keeps its command after refresh", async ({
  page,
}) => {
  const s = await prepare(page, false, false);
  await page.route("**/api/channels/providers", (r) =>
    r.fulfill({
      json: {
        enabled: true,
        providers: [
          {
            ...s.p,
            provider: "feishu",
            display_name: "Feishu",
            proactive_group_notifications: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/channels/feishu/connect", (r) => {
    expect(r.request().postDataJSON()).toEqual({ group_name: "Studio" });
    return r.fulfill({
      json: {
        provider: "feishu",
        mode: "binding_code",
        code,
        attempt_id: "receipt",
        expires_in: 600,
      },
    });
  });
  await page.route("**/api/channels/feishu/connect/receipt", (r) =>
    r.fulfill({ json: { connection_id: null } }),
  );
  await page.goto(url + "&chat_app=feishu");
  await page
    .getByLabel("Group for task messages", { exact: false })
    .fill("Studio");
  const connect = page.getByRole("button", {
    name: "Connect Feishu",
    exact: true,
  });
  await connect.scrollIntoViewIfNeeded();
  await pressControl(page, connect);
  await expect(page.getByText("/connect " + code)).toBeVisible();
  await page.reload();
  await expect(page.getByText("/connect " + code)).toBeVisible();
  await expect(page.getByText(/in the Studio group/)).toBeVisible();
});
