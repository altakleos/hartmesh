import { expect, test, type Page, type Route } from "@playwright/test";

import type { SynthDetail } from "../../src/core/agent-instances/synths";
import { enUS } from "../../src/core/i18n/locales/en-US";
import type {
  RemovedBot,
  TelegramPolicy,
} from "../../src/core/telegram-bots/api";
import { synthDetail } from "../fixtures/synth";

import { mockLangGraphAPI, type MockThread } from "./utils/mock-api";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import {
  openSettingsFromMenu,
  openSettingsSection,
  threeSizes,
} from "./utils/settings-menu";

const strings = enUS.telegramBots;
const READY = { enabled: true, bots: "ready", reason: null };
const NAME = strings.chatName;
const OPEN_CHAT = strings.action.openChat;
// What a screen reader hears of the short links on a row.
const openName = (name: string) => `${strings.action.open}: ${name}`;
const connectName = (name: string) => `${strings.action.connect}: ${name}`;
const setupName = (name: string) =>
  `Change setup: ${strings.row.menuTitle({ name })}`;
const DEEP_LINK = "/workspace?settings=channels";
// Built at run time: no tracked file may hold text of a token's shape.
const TOKEN = `${"1".repeat(9)}:${"A".repeat(35)}`;
const CONNECT = {
  url: "https://t.me/fixture_bot?start=code",
  expires_at: "2099-01-01T00:00:00Z",
};
// The three a Compose tenant starts with: two rows at laptop width.

function bot(overrides: Record<string, unknown> = {}) {
  return {
    id: "link-a",
    bot_id: 1,
    agent_kind: "lead_agent",
    agent_ref: "lead_agent",
    agent_name: NAME,
    bot_username: "fixture_bot",
    bot_name: NAME,
    url: "https://t.me/fixture_bot",
    origin: "pasted",
    managed_by: null,
    can_manage_bots: false,
    bind_mode: "code",
    state: "connected",
    health: "ok",
    connected_as: "Rosa",
    connect_expires_at: null,
    profile_synced: true,
    acts_paused_since: null,
    probing_ended: false,
    limited_since: null,
    delivery_pending: 0,
    delivery_degraded: false,
    delivery_failed: 0,
    webhook_host: null,
    topics_enabled: false,
    policy: null as string | null,
    last_update_at: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

const WAITING = {
  state: "waiting_connect",
  connected_as: null,
  connect_expires_at: "2099-01-01T00:00:00Z",
};
const SETTINGS = {
  timezone: "Europe/Lisbon",
  locale: "en-US",
  quiet_enabled: true,
  quiet_start: "21:00",
  quiet_end: "07:00",
  notify: "all",
  summary_enabled: true,
  summary_time: "08:00",
};

interface Telegram {
  policies: { instance_id: string; policy: string }[];
  removed: RemovedBot[];
  bots: ReturnType<typeof bot>[];
  settings: typeof SETTINGS | null;
  /** The answer of `METHOD /path`, the path after `/api/telegram-bots`. */
  answers: Record<string, (body: unknown) => [number, unknown]>;
  calls: { method: string; path: string; body: unknown }[];
}

function refused(status: number, reason: string, extra = {}) {
  return (): [number, unknown] => [
    status,
    { detail: "never shown", reason, ...extra },
  ];
}

async function mockTelegram(
  page: Page,
  {
    telegram = READY as unknown,
    bots = [],
    settings = null,
    answers = {},
    threads,
  }: {
    telegram?: unknown;
    bots?: ReturnType<typeof bot>[];
    settings?: typeof SETTINGS | null;
    answers?: Telegram["answers"];
    threads?: MockThread[];
  } = {},
): Promise<Telegram> {
  const state: Telegram = {
    bots,
    settings,
    answers,
    calls: [],
    policies: [],
    removed: [],
  };
  mockLangGraphAPI(page, {
    features: { telegram: telegram as Record<string, unknown> | null },
    threads,
  });
  const handle = async (route: Route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(
      "/api/telegram-bots",
      "",
    );
    const method = request.method();
    const key = `${method} ${path}`;
    const body: unknown = request.postDataJSON();
    if (key === "GET " || key === "GET /") {
      return route.fulfill({
        json: {
          bots: state.bots,
          limits: { per_person: 10, used: state.bots.length },
          settings: state.settings,
          quick_setup: {
            available: false,
            manager_link_id: null,
            manager_username: null,
          },
          pending_creation: null,
          removed_bots: state.removed,
          policies: state.policies,
          read_by_others: [],
        },
      });
    }
    if (key === "GET /admin/summary") {
      return route.fulfill({
        json: {
          enabled: true,
          reason: null,
          bots: 3,
          people: 2,
          polling: 2,
          failing: 1,
          held: 0,
          limits: { per_person: 10, deployment: 100 },
          voice: "available",
          voice_provider: "openai",
        },
      });
    }
    state.calls.push({ method, path, body });
    const answer = state.answers[key];
    const [status, json] = answer ? answer(body) : [200, {}];
    return route.fulfill({ status, json });
  };
  await page.route("**/api/telegram-bots", handle);
  await page.route("**/api/telegram-bots/**", handle);
  return state;
}

const section = (page: Page) =>
  page
    .getByText(strings.list.intro, { exact: true })
    .or(page.getByText(strings.list.introWithCustomAgents, { exact: true }));
const paste = (page: Page, text: string) =>
  page.getByLabel(strings.setup.step2.label).evaluate((input, value) => {
    const data = new DataTransfer();
    data.setData("text", value);
    input.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: data,
        bubbles: true,
        cancelable: true,
      }),
    );
  }, text);

async function openSetup(page: Page) {
  await page.goto(DEEP_LINK);
  await expect(section(page)).toBeVisible();
  await page
    .getByRole("button", { name: connectName(NAME), exact: true })
    .click();
}

async function openCreateStep(page: Page) {
  await page
    .getByRole("button", { name: strings.setup.continue, exact: true })
    .click();
}

async function openPasteStep(page: Page) {
  await page.getByText(strings.setup.step1.haveToken, { exact: true }).click();
}

test.describe("Telegram bots", () => {
  test("first bot: paste to Done, with the paragraph shown once", async ({
    page,
  }) => {
    const state = await mockTelegram(page, {
      telegram: { ...READY, voice: "available", voice_provider: "openai" },
      answers: {
        "POST ": () => {
          state.bots = [bot({ ...WAITING })];
          state.settings = SETTINGS;
          return [201, { bot: state.bots[0], connect: CONNECT }];
        },
      },
    });
    await openSetup(page);
    await expect(
      page.getByRole("heading", {
        name: strings.setup.before.title,
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      page.getByText(/after you agree to that service/),
    ).toBeVisible();
    await openCreateStep(page);
    await openPasteStep(page);

    await paste(page, `Use this token: ${TOKEN}`);
    await expect(page.getByRole("link", { name: OPEN_CHAT })).toHaveAttribute(
      "href",
      CONNECT.url,
    );
    expect(state.calls[0]?.body).toMatchObject({
      agent_kind: "lead_agent",
      agent_ref: "lead_agent",
      token: TOKEN,
      locale: "en-US",
    });

    state.bots = [bot()];
    await expect(
      page.getByRole("heading", {
        name: strings.setup.done.title({ name: NAME }),
      }),
    ).toBeVisible({ timeout: 10_000 });
    await expect(
      page.getByText(strings.setup.done.body({ telegramName: "Rosa" })),
    ).toBeVisible();
  });

  test("token refusals: no token, rejected, linked by me, linked by someone else, unreachable", async ({
    page,
  }) => {
    const answers: Telegram["answers"] = {};
    await mockTelegram(page, { answers });
    await openSetup(page);
    await openCreateStep(page);
    await openPasteStep(page);

    await paste(page, "not a token");
    await expect(page.getByText(strings.refusal.format)).toBeVisible();

    const cases: [() => [number, unknown], string][] = [
      [refused(400, "token-invalid"), strings.refusal.rejected],
      [
        refused(409, "bot-linked", { own: true, agent_name: "Maya" }),
        strings.refusal.inUseSelf({ other: "Maya", name: NAME }),
      ],
      [refused(409, "bot-linked", { own: false }), strings.refusal.inUseOther],
      [refused(502, "telegram-unreachable"), strings.refusal.unreachable],
    ];
    for (const [answer, sentence] of cases) {
      answers["POST "] = answer;
      await paste(page, TOKEN);
      await expect(page.getByText(sentence)).toBeVisible();
      await expect(page.getByText("never shown")).toHaveCount(0);
    }
  });

  test("a bot with a webhook is refused and Use it here adds it", async ({
    page,
  }) => {
    const answers: Telegram["answers"] = {
      "POST ": refused(409, "webhook-set", { webhook_host: "x.test" }),
    };
    const state = await mockTelegram(page, { answers });
    await openSetup(page);
    await openCreateStep(page);
    await openPasteStep(page);
    await paste(page, TOKEN);
    await page.getByRole("button", { name: strings.action.useHere }).click();
    await expect(page.getByText(strings.token.pasteOnceMore)).toBeVisible();
    answers["POST "] = () => {
      state.bots = [bot({ ...WAITING })];
      return [201, { bot: state.bots[0], connect: CONNECT }];
    };
    await paste(page, TOKEN);
    await expect(page.getByRole("link", { name: OPEN_CHAT })).toBeVisible();
    expect(state.calls.at(-1)?.body).toMatchObject({
      take_over_webhook: true,
    });
  });

  test("the time zone list appears when the browser reports none", async ({
    page,
  }) => {
    await page.addInitScript(() => {
      const original = Intl.DateTimeFormat;
      const stub = function (...args: []) {
        const formatter = new original(...args);
        const options = formatter.resolvedOptions.bind(formatter);
        formatter.resolvedOptions = () => ({ ...options(), timeZone: "" });
        return formatter;
      };
      Intl.DateTimeFormat = Object.assign(stub, original);
    });
    await mockTelegram(page);
    await openSetup(page);
    await openCreateStep(page);
    await openPasteStep(page);
    await expect(page.getByText(strings.setup.timezone.ask)).toBeVisible();
    await expect(page.getByLabel(strings.setup.step2.label)).toBeDisabled();
  });

  test("the connect link expires and is renewed", async ({ page }) => {
    const state = await mockTelegram(page, {
      bots: [bot({ ...WAITING, connect_expires_at: "2020-01-01T00:00:00Z" })],
      answers: {
        "POST /link-a/connect": () => {
          state.bots = [bot({ ...WAITING })];
          return [200, CONNECT];
        },
      },
    });
    await page.goto(DEEP_LINK);
    await expect(page.getByText(strings.state.expired)).toBeVisible();
    await page.getByRole("button", { name: strings.action.newLink }).click();
    const link = page.getByRole("link", { name: OPEN_CHAT });
    await expect(link).toHaveAttribute("href", CONNECT.url);
    await expect(link).toBeFocused();
  });

  test(
    "closing completed setup focuses the connected bot's first action",
    { tag: "@phone" },
    async ({ page }) => {
      const state = await mockTelegram(page, {
        answers: {
          "POST ": () => {
            state.bots = [bot({ ...WAITING })];
            state.settings = SETTINGS;
            return [201, { bot: state.bots[0], connect: CONNECT }];
          },
        },
      });
      await openSetup(page);
      await openCreateStep(page);
      await openPasteStep(page);
      await paste(page, TOKEN);
      const setup = page.locator(".telegram-setup-dialog");
      await expect(setup.getByRole("link", { name: OPEN_CHAT })).toBeVisible();
      state.bots = [bot()];
      await expect(
        setup.getByRole("heading", {
          name: strings.setup.done.title({ name: NAME }),
        }),
      ).toBeFocused({ timeout: 10_000 });
      await page.keyboard.press("Escape");
      await expect(setup).toHaveCount(0);
      await expect(
        page.locator('[data-telegram-target="chat"]').getByRole("link", {
          name: openName(NAME),
          exact: true,
        }),
      ).toBeFocused();
    },
  );

  test(
    "replacing an expired setup link focuses Open the chat",
    { tag: "@phone" },
    async ({ page }) => {
      const state = await mockTelegram(page, {
        bots: [bot({ ...WAITING, connect_expires_at: "2020-01-01T00:00:00Z" })],
        answers: {
          "POST /link-a/connect": () => {
            state.bots = [bot({ ...WAITING })];
            return [200, CONNECT];
          },
        },
      });
      await page.goto(`${DEEP_LINK}&telegram=chat&telegram_setup=1`);
      const setup = page.locator(".telegram-setup-dialog");
      const renew = setup.getByRole("button", { name: strings.action.newLink });
      await renew.click();
      const link = setup.getByRole("link", { name: OPEN_CHAT });
      await expect(link).toHaveAttribute("href", CONNECT.url);
      await expect(link).toBeFocused();
      await expect(renew).toHaveCount(0);
    },
  );

  test.describe(
    "renewing an expired link on a bot's card",
    { tag: "@phone" },
    () => {
      test.beforeEach(async ({ page, isMobile, browserName }) => {
        await page.setViewportSize(
          isMobile
            ? browserName === "webkit"
              ? { width: 375, height: 667 }
              : { width: 360, height: 640 }
            : { width: 1280, height: 800 },
        );
      });

      test("focuses the replacement link after a keyboard press", async ({
        page,
      }) => {
        const state = await mockTelegram(page, {
          bots: [
            bot({ ...WAITING, connect_expires_at: "2020-01-01T00:00:00Z" }),
          ],
          answers: {
            "POST /link-a/connect": () => {
              state.bots = [bot({ ...WAITING })];
              return [200, CONNECT];
            },
          },
        });
        await page.goto(DEEP_LINK);
        const card = page.locator('[data-telegram-target="chat"]');
        const renew = card.getByRole("button", {
          name: strings.action.newLink,
        });
        await renew.focus();
        await page.keyboard.press("Enter");
        const link = card.getByRole("link", { name: OPEN_CHAT });
        await expect(link).toHaveAttribute("href", CONNECT.url);
        await expect(link).toBeFocused();
        await expect(card.locator("a:focus-visible")).toHaveText(OPEN_CHAT);
        await expect(link).not.toHaveCSS("box-shadow", "none");
      });

      test("keeps focus on the button if renewal is refused", async ({
        page,
      }) => {
        const state = await mockTelegram(page, {
          bots: [
            bot({ ...WAITING, connect_expires_at: "2020-01-01T00:00:00Z" }),
          ],
          answers: { "POST /link-a/connect": refused(409, "renewal-refused") },
        });
        await page.goto(DEEP_LINK);
        const card = page.locator('[data-telegram-target="chat"]');
        const renew = card.getByRole("button", {
          name: strings.action.newLink,
        });
        await renew.focus();
        await page.keyboard.press("Enter");
        await expect(
          page.getByText(strings.refusal.failed, { exact: true }),
        ).toBeVisible();
        await expect(renew).toBeEnabled();
        await expect(renew).toBeFocused();
        await expect(card.getByRole("link", { name: OPEN_CHAT })).toHaveCount(
          0,
        );
        expect(
          state.calls.filter(
            ({ method, path }) =>
              method === "POST" && path === "/link-a/connect",
          ),
        ).toHaveLength(1);
      });
    },
  );

  test("QR codes at desktop width only", async ({ page }) => {
    const images: string[] = [];
    page.on("request", (request) => {
      if (request.resourceType() === "image") {
        images.push(request.url());
      }
    });
    const state = await mockTelegram(page, {
      answers: {
        "POST ": () => {
          state.bots = [bot({ ...WAITING })];
          return [201, { bot: state.bots[0], connect: CONNECT }];
        },
      },
    });
    await openSetup(page);
    await openCreateStep(page);
    await page.getByRole("button", { name: strings.setup.onPhoneLink }).click();
    await expect(
      page.getByRole("img", { name: strings.setup.onPhoneQr }),
    ).toBeVisible();
    await openPasteStep(page);
    await paste(page, TOKEN);
    await expect(
      page.getByRole("img", { name: strings.setup.step3.qr }),
    ).toBeVisible();
    expect(images.filter((url) => url.includes("code"))).toEqual([]);

    await page.setViewportSize({ width: 390, height: 800 });
    await expect(
      page.getByRole("img", { name: strings.setup.step3.qr }),
    ).toHaveCount(0);
  });

  test("every row of the table shows its sentence and button", async ({
    page,
  }) => {
    const rows: [Record<string, unknown>, string, string | null][] = [
      [{ state: "held" }, strings.state.held, strings.action.reconnect],
      [
        { health: "secret_unreadable" },
        strings.state.unreadableKey,
        strings.action.pasteToken,
      ],
      [
        { health: "token_rejected" },
        strings.state.tokenRejected,
        strings.action.pasteToken,
      ],
      [
        { health: "conflict", webhook_host: "x.test" },
        strings.state.conflictWebhook,
        strings.action.useHere,
      ],
      [
        { health: "conflict" },
        strings.state.conflict,
        strings.action.pasteToken,
      ],
      [
        { health: "conflict", probing_ended: true },
        strings.state.conflictStopped,
        strings.action.tryNow,
      ],
      [{ health: "unreachable" }, strings.state.unreachable, null],
      [{ state: "blocked" }, strings.state.blocked({ name: NAME }), "Open"],
      [
        { ...WAITING, connect_expires_at: "2020-01-01T00:00:00Z" },
        strings.state.expired,
        strings.action.newLink,
      ],
      [{ ...WAITING }, strings.state.waiting, OPEN_CHAT],
      [{ delivery_failed: 1 }, strings.state.deliveryFailed, "Open"],
      [
        { profile_synced: false },
        strings.state.profileStale,
        strings.action.applyProfile,
      ],
      [{}, strings.state.connected({ telegramName: "Rosa" }), "Open"],
    ];
    const state = await mockTelegram(page);
    for (const [fields, sentence, button] of rows) {
      await test.step(sentence, async () => {
        state.bots = [bot(fields)];
        await page.goto(DEEP_LINK);
        await expect(
          page
            .getByRole("region", { name: "Telegram" })
            .getByText(sentence, { exact: true }),
        ).toBeVisible();
        if (button) {
          await expect(
            page
              .locator("[data-telegram-row]")
              .getByText(button, { exact: true })
              .first(),
          ).toBeVisible();
        }
      });
    }
  });

  test("conflict: Try now after checking stopped; That was me after the conflict ended", async ({
    page,
  }) => {
    const state = await mockTelegram(page, {
      bots: [bot({ health: "conflict", probing_ended: true })],
      answers: {
        "POST /link-a/retry": () => {
          state.bots = [bot({ acts_paused_since: "2026-01-01T00:00:00Z" })];
          return [200, { bot: state.bots[0] }];
        },
        "POST /link-a/acknowledge-conflict": () => {
          state.bots = [bot()];
          return [200, { bot: state.bots[0] }];
        },
      },
    });
    await page.goto(DEEP_LINK);
    await expect(
      page.getByRole("button", { name: strings.action.thatWasMe }),
    ).toHaveCount(0);
    await page.getByRole("button", { name: strings.action.tryNow }).click();
    await page.getByRole("button", { name: strings.action.thatWasMe }).click();
    await page
      .getByRole("button", { name: strings.confirm.thatWasMe.button })
      .click();
    await expect(page.getByText(strings.toast.thatWasMe)).toBeVisible();
    await expect(
      page.getByText(strings.state.connected({ telegramName: "Rosa" })),
    ).toBeVisible();
  });

  test("new token: the same bot stays connected, another bot waits for Start", async ({
    page,
  }) => {
    const answers: Telegram["answers"] = {
      "POST /link-a/token": () => [
        200,
        { bot: bot(), managed_replaced: 0, replacement_status: "committed" },
      ],
    };
    const state = await mockTelegram(page, {
      bots: [bot({ health: "token_rejected" })],
      answers,
    });
    await page.goto(DEEP_LINK);
    const row = page.locator("[data-telegram-row]").first();
    await row
      .getByRole("button", { name: strings.action.pasteToken })
      .first()
      .click();
    await paste(page, TOKEN);
    await expect(
      page.getByText(strings.toast.tokenReplaced({ name: NAME })),
    ).toBeVisible();

    const other = bot({ id: "link-b", bot_id: 2, ...WAITING });
    answers["POST /link-a/token"] = () => {
      state.bots = [other];
      return [
        200,
        {
          bot: other,
          connect: CONNECT,
          managed_replaced: 0,
          replacement_status: "committed",
        },
      ];
    };
    await row
      .getByRole("button", { name: strings.action.pasteToken })
      .first()
      .click();
    await paste(page, TOKEN);
    await expect(page.getByText(strings.toast.botReplaced)).toBeVisible();
    await expect(
      page.getByText(strings.state.replaced({ name: NAME })),
    ).toBeVisible();
  });

  test("a token equal to the stored one shows its sentence and leaves the pause", async ({
    page,
  }) => {
    await mockTelegram(page, {
      bots: [bot({ acts_paused_since: "2026-01-01T00:00:00Z" })],
      answers: { "POST /link-a/token": refused(409, "token-same") },
    });
    await page.goto(DEEP_LINK);
    await page
      .locator("[data-telegram-row]")
      .getByRole("button", { name: strings.action.pasteToken })
      .first()
      .click();
    await paste(page, TOKEN);
    await expect(page.getByText(strings.token.same)).toBeVisible();
    await expect(page.getByLabel(strings.setup.step2.label)).toHaveValue("");
  });

  test("different account, remove, disconnect all", async ({ page }) => {
    const state = await mockTelegram(page, {
      bots: [bot()],
      answers: {
        "POST /link-a/disconnect": () => {
          state.bots = [bot({ ...WAITING })];
          return [200, { bot: state.bots[0], connect: CONNECT }];
        },
        "POST /disconnect-all": () => [200, { disconnected: 1 }],
        "DELETE /link-a": () => {
          state.bots = [];
          return [204, undefined];
        },
      },
    });
    await page.goto(DEEP_LINK);
    const menu = page.getByRole("button", { name: setupName(NAME) });

    await menu.click();
    await page
      .getByRole("button", { name: strings.action.otherAccount })
      .click();
    await page
      .getByRole("button", { name: strings.confirm.otherAccount.button })
      .click();
    await expect(page.getByText(strings.toast.disconnected)).toBeVisible();
    await expect(page.getByRole("link", { name: OPEN_CHAT })).toHaveAttribute(
      "href",
      CONNECT.url,
    );

    await page.getByRole("button", { name: strings.lost.button }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: strings.lost.button })
      .click();
    await expect(page.getByText(strings.toast.lost)).toBeVisible();
    await expect(page.getByRole("link", { name: OPEN_CHAT })).toHaveCount(0);

    await menu.click();
    await page.getByRole("button", { name: strings.action.remove }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: strings.confirm.remove.button })
      .click();
    await expect(page.getByText(strings.toast.removed)).toBeVisible();
    await expect(
      page
        .getByRole("region", { name: "Telegram" })
        .getByText(strings.state.none, { exact: true }),
    ).toBeVisible();
  });

  test("the settings block saves each control; a language change is sent", async ({
    page,
  }) => {
    const state = await mockTelegram(page, {
      bots: [bot()],
      settings: SETTINGS,
      answers: { "PUT /settings": () => [200, SETTINGS] },
    });
    await page.goto(DEEP_LINK);
    await page
      .getByRole("combobox", { name: strings.prefs.language.label })
      .click();
    await page.getByRole("option", { name: "中文" }).click();
    await expect(page.getByText(strings.prefs.saved)).toBeVisible();
    expect(state.calls.at(-1)?.body).toEqual({ locale: "zh-CN" });
  });

  test("the three message settings are saved", async ({ page }) => {
    const state = await mockTelegram(page, {
      bots: [bot()],
      settings: SETTINGS,
      answers: { "PUT /settings": () => [200, SETTINGS] },
    });
    await page.goto(DEEP_LINK);
    await page
      .getByRole("combobox", { name: strings.prefs.notify.label })
      .click();
    await page
      .getByRole("option", { name: strings.prefs.notify.questions })
      .click();
    await expect
      .poll(() =>
        state.calls
          .filter((call) => call.method === "PUT")
          .map((call) => call.body),
      )
      .toContainEqual({ notify: "questions" });
    await page.getByRole("switch", { name: strings.prefs.quiet.label }).click();
    await expect
      .poll(() =>
        state.calls
          .filter((call) => call.method === "PUT")
          .map((call) => call.body),
      )
      .toContainEqual({ quiet_enabled: false });
    await page
      .getByRole("switch", { name: strings.prefs.summary.label })
      .click();
    await expect
      .poll(() =>
        state.calls
          .filter((call) => call.method === "PUT")
          .map((call) => call.body),
      )
      .toContainEqual({ summary_enabled: false });
  });

  test("an answer that offered a page shows the link, and the link opens the page", async ({
    page,
  }) => {
    const threadId = "00000000-0000-0000-0000-0000000000b1";
    await mockTelegram(page, {
      threads: [
        {
          thread_id: threadId,
          title: "A chat",
          messages: [
            { id: "m1", type: "human", content: "Where is it?" },
            {
              id: "m2",
              type: "ai",
              content: "",
              tool_calls: [
                { id: "call", name: "show_web_page", args: { key: "account" } },
              ],
            },
            {
              id: "m3",
              type: "tool",
              name: "show_web_page",
              tool_call_id: "call",
              content: "A button is shown under your reply.",
              artifact: {
                web_page: { version: 1, kind: "web_page", key: "account" },
              },
            },
            { id: "m4", type: "ai", content: "It is on your account page." },
          ],
        },
      ],
    });
    await page.goto(`/workspace/chats/${threadId}`);
    const links = page.getByTestId("web-page-links");
    await expect(links).toBeVisible();
    const link = links.getByRole("link", { name: strings.webPage.account });
    await expect(link).toHaveAttribute(
      "href",
      `/workspace/chats/${threadId}?settings=account`,
    );
    await expect(async () => {
      await link.click();
      await expect(page.getByRole("dialog")).toBeVisible({ timeout: 1000 });
    }).toPass();
  });

  test(
    "off, secret missing, moved, copy running: notice and no button",
    { tag: "@phone" },
    async ({ page }) => {
      for (const [telegram, sentence] of [
        [
          { enabled: false, bots: "unavailable", reason: "off" },
          strings.unavailable.notSetUp,
        ],
        [
          { enabled: true, bots: "unavailable", reason: "secret-missing" },
          strings.unavailable.notSetUp,
        ],
        [
          { enabled: true, bots: "unavailable", reason: "host-changed" },
          /confirms which server should connect to Telegram/,
        ],
        [
          { enabled: true, bots: "unavailable", reason: "polled-elsewhere" },
          strings.unavailable.polledElsewhere,
        ],
      ] as const) {
        await page.unrouteAll({ behavior: "ignoreErrors" });
        await mockTelegram(page, { telegram });
        await page.goto(DEEP_LINK);
        await expect(page.getByTestId("telegram-notice")).toContainText(
          sentence,
        );
        const row = page.locator('[data-telegram-target="chat"]');
        if (telegram.reason === "off" || telegram.reason === "secret-missing") {
          await expect(row).toHaveCount(0);
          await expect(section(page)).toHaveCount(0);
          await expect(page.getByText(/Reference for support/)).toHaveCount(0);
        } else {
          await expect(row).toContainText(sentence);
        }
        await expect(
          page.getByRole("button", { name: connectName(NAME) }),
        ).toHaveCount(0);
      }
    },
  );

  test(
    "Change setup shows the last message in local time, and a removal is announced",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height: 640 });
      const message = new Date();
      message.setHours(16, 0, 0, 0);
      const state = await mockTelegram(page, {
        bots: [bot({ last_update_at: message.toISOString() })],
        answers: {
          "DELETE /link-a": () => {
            state.bots = [];
            return [204, undefined];
          },
        },
      });
      await page.goto(DEEP_LINK);
      const card = page.locator('[data-telegram-target="chat"]');
      const menu = card.getByRole("button", { name: setupName(NAME) });
      const actions = page.getByRole("dialog", {
        name: strings.row.menuTitle({ name: NAME }),
      });
      await expect(
        card.getByText(strings.state.connected({ telegramName: "Rosa" })),
      ).toBeVisible();
      const localTime = await page.evaluate(
        (value) =>
          new Intl.DateTimeFormat("en-US", {
            hour: "numeric",
            minute: "2-digit",
          }).format(new Date(value)),
        message.toISOString(),
      );
      await menu.click();
      await expect(actions).toContainText("@fixture_bot");
      await expect(actions).toContainText(
        strings.row.lastToday({ time: localTime }),
      );

      const earlier = new Date(message);
      earlier.setMonth(earlier.getMonth() - 2, 5);
      state.bots = [bot({ last_update_at: earlier.toISOString() })];
      await page.reload();
      const localDate = await page.evaluate(
        (value) =>
          new Intl.DateTimeFormat("en-US", {
            month: "short",
            day: "numeric",
          }).format(new Date(value)),
        earlier.toISOString(),
      );
      await menu.click();
      await expect(actions).toContainText(
        strings.row.lastUsed({ date: localDate, time: localTime }),
      );
      const names = await actions.getByRole("button").allTextContents();
      expect(names.filter((name) => name !== "Close")).toEqual([
        strings.action.pasteToken,
        strings.action.applyProfile,
        strings.action.otherAccount,
        strings.action.remove,
      ]);
      await actions
        .getByRole("button", { name: strings.action.remove })
        .click();
      await page
        .getByRole("alertdialog")
        .getByRole("button", { name: strings.confirm.remove.button })
        .click();
      await expect(
        page
          .locator('[aria-live="polite"]')
          .filter({ hasText: strings.toast.removed }),
      ).toBeVisible();
      await expect(
        card.getByRole("button", { name: strings.action.connect }),
      ).toBeFocused();
    },
  );

  // A case for each width: together they took most of one case's time.
  for (const [width, height] of [
    [320, 640],
    [360, 480],
    [375, 640],
    [768, 800],
    [1280, 800],
  ] as const)
    test(
      `keeps setup within the window at ${width} px and in both themes`,
      { tag: "@phone" },
      async ({ page }) => {
        await mockTelegram(page);
        await page.setViewportSize({ width, height });
        for (const theme of ["light", "dark"]) {
          await page.emulateMedia({ colorScheme: theme as "light" | "dark" });
          await openSetup(page);
          const sheet = page.locator(".telegram-setup-dialog");
          const foot = sheet.locator('[data-slot="dialog-footer"]');
          const check = async (name: string) => {
            const control = foot.getByRole("button", { name, exact: true });
            await expect(control).toBeInViewport({ ratio: 1 });
            const size = (await control.boundingBox())!;
            expect(size.height).toBeGreaterThanOrEqual(36);
            const geometry = await sheet.evaluate((element) => ({
              width: element.getBoundingClientRect().width,
              height: element.getBoundingClientRect().height,
              overflow: element.scrollWidth - element.clientWidth,
            }));
            expect(geometry.width).toBeLessThanOrEqual(width);
            expect(geometry.height).toBeLessThanOrEqual(height - 23.9);
            expect(geometry.overflow).toBeLessThanOrEqual(1);
          };
          await check(strings.setup.continue);
          await openCreateStep(page);
          await check(strings.setup.step1.open);
          await openPasteStep(page);
          await check(strings.setup.step2.paste);
          await page.goBack();
          await expect(sheet).toHaveCount(0);
          await expect(page).not.toHaveURL(/telegram=/);
          await expect(section(page)).toBeVisible();
        }
      },
    );

  test("administrator sees counts and no username", async ({ page }) => {
    await mockTelegram(page, { bots: [bot()] });
    await page.goto(DEEP_LINK);
    // The person's own page has the username behind Change setup, and no
    // numbers of the company.
    await page.getByRole("button", { name: setupName(NAME) }).click();
    await expect(page.getByText("@fixture_bot")).toBeVisible();
    await page.keyboard.press("Escape");
    const counts = page.getByText(
      "3 bots for 2 people: 2 working, 1 needs its owner's attention.",
    );
    await expect(counts).toHaveCount(0);
    await page
      .getByRole("button", { name: /Apps for the company.*1 of 1 switched on/ })
      .click();
    await page.getByRole("button", { name: "Details: Telegram" }).click();
    await expect(counts).toBeVisible();
    await expect(
      page.getByText(strings.admin.limits({ perPerson: 10, limit: 100 })),
    ).toBeVisible();
    await expect(
      page.getByText(/one of the AI services already used here/),
    ).toBeVisible();
    await expect(page.getByText("@fixture_bot")).toHaveCount(0);
    await expect(counts.locator("..")).not.toContainText("@");
  });

  test("no features answer: nothing renders", async ({ page }) => {
    await mockTelegram(page, { telegram: null });
    const answered = page.waitForResponse("**/api/features");
    await page.goto(DEEP_LINK);
    await answered;
    await expect(
      page.getByText(enUS.settings.channels.description),
    ).toBeVisible();
    await expect(section(page)).toHaveCount(0);
    await expect(page.getByTestId("telegram-welcome-card")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("textbox").first()).toBeVisible();
    await expect(page.getByTestId("telegram-welcome-card")).toHaveCount(0);
  });

  test("welcome-page card: shown until Not now", async ({ page }) => {
    await mockTelegram(page);
    await page.goto("/workspace/chats/new");
    const card = page.getByTestId("telegram-welcome-card");
    await expect(card).toBeVisible();
    await card.getByRole("button", { name: strings.offer.later }).click();
    await expect(card).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("textbox").first()).toBeVisible();
    await expect(card).toHaveCount(0);
  });

  test("the welcome card respects the server's decision for the first connection", async ({
    page,
  }) => {
    await mockTelegram(page, {
      telegram: { enabled: true, bots: "unavailable", reason: "host-changed" },
    });
    const availability = page.waitForResponse("**/api/features");
    await page.goto("/workspace/chats/new");
    await availability;
    await expect(page.getByTestId("add-attachments-button")).toBeVisible();
    const card = page.getByTestId("telegram-welcome-card");
    await expect(card).toHaveCount(0);
    const connect = card.getByRole("button", { name: strings.action.connect });

    await page.unrouteAll({ behavior: "ignoreErrors" });
    await mockTelegram(page);
    await page.reload();
    await connect.click();
    await expect(
      page.getByRole("heading", { name: strings.setup.title({ name: NAME }) }),
    ).toBeVisible();
  });

  test("the welcome card leaves Home where it was on a laptop", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1366, height: 657 });
    await mockTelegram(page);
    // Routed after the shared mock so these win.
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          agents_api: { enabled: true },
          telegram: READY,
          ui: { profile: "business" },
          // Without it the page draws a files notice a Compose tenant never sees.
          storage_spaces: { enabled: true, state: "ready", own: "ready" },
        },
      }),
    );
    await page.goto("/workspace/chats/new");
    const card = page.getByTestId("telegram-welcome-card");
    await expect(card).toBeVisible();
    const composer = page.getByPlaceholder(enUS.composer.placeholder);
    await expect(composer).toBeInViewport();
    await composer.click();
    await composer.fill("Draft a message");
    await expect(composer).toHaveValue("Draft a message");
    await card.getByRole("button", { name: strings.offer.later }).click();
    await expect(card).toHaveCount(0);
  });

  test(
    "keeps one setup step, focus and the Telegram target through reloads",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height: 640 });
      await page.addInitScript((token) => {
        Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: {
            writeText: async (text: string) => {
              localStorage.setItem("test-copied-username", text);
            },
            readText: async () => token,
          },
        });
      }, TOKEN);
      const opened: string[] = [];
      await page.context().route("https://t.me/**", async (route) => {
        opened.push(route.request().url());
        await route.fulfill({ body: "Telegram fixture" });
      });
      const state = await mockTelegram(page, {
        answers: {
          "POST ": () => {
            state.bots = [bot({ ...WAITING })];
            state.settings = SETTINGS;
            return [201, { bot: state.bots[0], connect: CONNECT }];
          },
        },
      });
      const step = (title: string) =>
        page.getByRole("heading", { name: title, exact: true });
      const foot = page.locator(
        '[data-slot="dialog-content"].telegram-setup-dialog > [data-slot="dialog-footer"]',
      );
      const close = page
        .locator(".telegram-setup-dialog")
        .getByRole("button", { name: "Close", exact: true });

      await openSetup(page);
      await expect(step(strings.setup.before.title)).toBeFocused();
      await expect(
        page.locator(".telegram-setup-dialog").getByRole("listitem"),
      ).toHaveCount(5);
      await expect(
        foot.getByRole("button", { name: strings.setup.continue }),
      ).toBeInViewport();
      await expect(page).toHaveURL(/telegram=chat/);
      await openCreateStep(page);
      await expect(step(strings.setup.step1.title)).toBeFocused();
      await expect(page.locator(".telegram-setup-dialog ol > li")).toHaveCount(
        4,
      );
      await expect(
        page.getByRole("img", { name: strings.setup.onPhoneQr }),
      ).toHaveCount(0);
      const copy = await page
        .getByRole("button", {
          name: strings.setup.step1.copyAgain,
          exact: true,
        })
        .boundingBox();
      const another = await page
        .getByRole("button", { name: strings.setup.step1.another })
        .boundingBox();
      expect(another!.x - copy!.x - copy!.width).toBeGreaterThanOrEqual(7.9);
      await page.reload();
      await expect(step(strings.setup.before.title)).toBeFocused();
      await openCreateStep(page);
      await foot
        .getByRole("button", { name: strings.setup.step1.open })
        .click();
      await expect.poll(() => opened).toContain("https://t.me/BotFather");
      const copied = await page.evaluate(() =>
        localStorage.getItem("test-copied-username"),
      );
      expect(copied).toMatch(/_bot$/);
      await expect(
        page.getByText(strings.setup.step1.copied({ username: copied! })),
      ).toBeVisible();
      await expect(step(strings.setup.step2.title)).toBeFocused();

      await page.reload();
      await expect(step(strings.setup.step2.title)).toBeFocused();
      const token = page.getByLabel(strings.setup.step2.label);
      await expect(token).not.toHaveAttribute("placeholder");
      await token.fill("no token");
      await foot
        .getByRole("button", { name: strings.setup.step2.check })
        .click();
      await expect(token).toBeFocused();
      await expect(page.getByText(strings.refusal.format)).toBeVisible();
      await token.clear();
      await foot
        .getByRole("button", { name: strings.setup.step2.paste, exact: true })
        .click();
      await expect(step(strings.setup.step3.title)).toBeFocused();
      await expect(page.getByText(strings.setup.step3.waiting)).toBeVisible();
      await expect(
        foot.getByRole("link", { name: OPEN_CHAT }),
      ).toBeInViewport();
      await expect(
        page.getByRole("img", { name: strings.setup.step3.qr }),
      ).toHaveCount(0);

      await page.reload();
      await expect(step(strings.setup.step3.title)).toBeFocused();
      await expect(page).toHaveURL(/telegram=chat/);
      state.bots = [bot()];
      const done = step(strings.setup.done.title({ name: NAME }));
      await expect(done).toBeFocused({ timeout: 10_000 });
      await page.reload();
      await expect(done).toBeFocused();
      await close.click();
      await expect(page).not.toHaveURL(/telegram=/);
      await expect(
        page.getByRole("link", { name: strings.action.open }),
      ).toBeVisible();
      expect(state.calls.filter(({ method }) => method !== "GET")).toHaveLength(
        1,
      );
    },
  );

  test(
    "the setup traps Tab and returns focus after Escape",
    { tag: "@phone" },
    async ({ page }) => {
      await mockTelegram(page);
      await page.goto(DEEP_LINK);
      await expect(section(page)).toBeVisible();
      const opener = page
        .getByRole("button", { name: connectName(NAME), exact: true })
        .first();
      await opener.focus();
      await page.keyboard.press("Enter");
      const dialog = page.getByRole("dialog", {
        name: strings.setup.title({ name: NAME }),
      });
      await expect(
        dialog.getByRole("heading", { name: strings.setup.before.title }),
      ).toBeFocused();
      for (let presses = 0; presses < 5; presses++) {
        await page.keyboard.press("Tab");
        expect(
          await dialog.evaluate((node) =>
            node.contains(document.activeElement),
          ),
        ).toBe(true);
      }
      await page.keyboard.press("Escape");
      await expect(page).not.toHaveURL(/telegram=/);
      await expect(opener).toBeFocused();
    },
  );

  test("a link opens its named set-up and clears the target when closed", async ({
    page,
  }) => {
    await mockTelegram(page);
    await page.goto(`${DEEP_LINK}&telegram=chat`);
    await expect(
      page.getByRole("heading", { name: strings.setup.title({ name: NAME }) }),
    ).toBeVisible();
    await expect(page).toHaveURL(/telegram=chat/);
    await page.keyboard.press("Escape");
    await expect(page).not.toHaveURL(/telegram=/);
    await expect(section(page)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(section(page)).toHaveCount(0);
    await expect(page).not.toHaveURL(/settings=/);
  });

  test(
    "a phone reaches every control of the section",
    { tag: "@phone" },
    async ({ page }) => {
      const name = "customer-support-assistant";
      await page.setViewportSize({ width: 390, height: 844 });
      await mockTelegram(page, {
        bots: [
          bot(),
          bot({
            ...WAITING,
            id: "link-b",
            bot_id: 2,
            agent_kind: "custom_agent",
            agent_ref: name,
            agent_name: name,
            bot_name: name,
            bot_username: "customersupportassis_x7q2_bot",
          }),
        ],
      });
      await page.goto(DEEP_LINK);
      await expect(section(page)).toBeVisible();
      const menu = page.getByRole("button", { name: setupName(name) });
      await menu.scrollIntoViewIfNeeded();
      const box = await menu.boundingBox();
      expect(box!.x + box!.width).toBeLessThanOrEqual(390);
      await menu.click();
      await expect(
        page.getByRole("button", { name: strings.action.remove }),
      ).toBeVisible();
    },
  );
});

const OWN_ID = "a".repeat(32);
const SHARED_ID = "c".repeat(32);
const INSTANCE_READY = {
  enabled: true,
  execution: "ready",
  reason: null as string | null,
  synths: { allowed: 8, in_use: 2, per_user: 3, mine: 1 },
};
function telegramInstance(overrides: Partial<SynthDetail> = {}): SynthDetail {
  return synthDetail({
    id: OWN_ID,
    name: "Mira",
    owner_id: "default",
    ...overrides,
  });
}
async function mockInstanceTelegram(page: Page) {
  const state = Object.assign(await mockTelegram(page), {
    instances: [
      telegramInstance(),
      telegramInstance({
        id: SHARED_ID,
        name: "Ada",
        access: "shared",
        owner_id: "colleague",
      }),
    ],
    feature: structuredClone(INSTANCE_READY),
    policy: "allowed" as TelegramPolicy,
    listFails: false,
    detailGate: null as Promise<void> | null,
    detailReads: 0,
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: state.feature,
        telegram: READY,
        storage_spaces: {
          enabled: true,
          state: "ready",
          own: "ready",
          reason: null,
          user_spaces: true,
        },
      },
    }),
  );
  await page.route("**/api/v1/auth/users**", (route) => {
    const ids =
      new URL(route.request().url()).searchParams.get("ids")?.split(",") ?? [];
    return route.fulfill({
      json: {
        users: ids.map((id) => ({
          id,
          name: id === "colleague" ? "Alex" : "Reader",
          email: `${id}@example.test`,
          active: true,
        })),
      },
    });
  });
  await page.route("**/api/agent-instances**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith("/agent-instances")) {
      if (state.listFails) return route.fulfill({ status: 503, json: {} });
      const filter = url.searchParams.get("filter");
      return route.fulfill({
        json: {
          instances: state.instances.filter(
            (instance) =>
              !filter || (filter === "mine") === (instance.access === "owner"),
          ),
          synths: state.feature.synths,
          unfinished: [],
          loaded_at: "2026-01-01T12:00:00Z",
        },
      });
    }
    if (path.endsWith("/notices"))
      return route.fulfill({ json: { new_for_me: 0, ownerless: null } });
    if (path.endsWith("/definition"))
      return route.fulfill({
        json: {
          revision: "d".repeat(64),
          brief: "Read and summarize.",
          settings: { description: "Helps with documents." },
        },
      });
    if (path.endsWith("/lifecycle"))
      return route.fulfill({ json: { operations: [] } });
    if (path.endsWith("/sharing"))
      return route.fulfill({
        json: { owner_id: "default", people: [{ user_id: "colleague" }] },
      });
    if (path.endsWith("/work")) return route.fulfill({ json: { work: [] } });
    if (path.endsWith("/conversations"))
      return route.fulfill({ json: { conversations: [] } });
    if (path.endsWith("/memory"))
      return route.fulfill({ status: 501, json: {} });
    const instance = state.instances.find((instance) =>
      path.endsWith(`/${instance.id}`),
    );
    if (instance) {
      state.detailReads++;
      await state.detailGate;
      return route.fulfill({ json: instance });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  const policyPath = `/instances/${OWN_ID}/policy`;
  state.answers[`GET ${policyPath}`] = () => [
    200,
    { policy: state.policy, people: 2, connected: 1 },
  ];
  state.answers[`PUT ${policyPath}`] = (body) => {
    state.policy = (body as { policy: TelegramPolicy }).policy;
    state.policies =
      state.policy === "allowed"
        ? []
        : [{ instance_id: OWN_ID, policy: state.policy }];
    state.bots = state.bots.map((entry) =>
      entry.agent_ref === OWN_ID
        ? {
            ...entry,
            policy: state.policy,
            health: state.policy === "off" ? "policy_off" : "ok",
          }
        : entry,
    );
    return [200, { policy: state.policy, people: 2, connected: 1 }];
  };
  return state;
}
const instanceRow = (page: Page, id = OWN_ID) =>
  page.locator(`[data-telegram-target="agent.${id}"]`);

test.describe("Telegram synth bots", () => {
  test("availability waits for complete reads and explains deployment limits", async ({
    page,
  }) => {
    const state = await mockInstanceTelegram(page);
    state.listFails = true;
    let finish!: () => void;
    state.detailGate = new Promise((resolve) => {
      finish = resolve;
    });
    await page.goto(DEEP_LINK, { waitUntil: "domcontentloaded" });
    // Workspace hydration is separate from the failed-discovery assertion.
    await expect(section(page)).toBeVisible({ timeout: 30_000 });
    await expect(
      page.getByRole("button", { name: strings.action.tryAgain, exact: true }),
    ).toBeVisible();
    state.listFails = false;
    await page
      .getByRole("button", { name: strings.action.tryAgain, exact: true })
      .click();
    await expect(
      instanceRow(page).getByRole("button", { name: strings.action.connect }),
    ).toBeDisabled();
    await expect.poll(() => state.detailReads).toBeGreaterThan(0);
    finish();
    state.detailGate = null;
    await expect(
      instanceRow(page).getByRole("button", { name: strings.action.connect }),
    ).toBeEnabled();
    await expect(
      instanceRow(page, SHARED_ID).getByRole("button", {
        name: strings.action.connect,
      }),
    ).toBeEnabled();
    for (const reason of ["operator-hold", "agents-none", "host-replaced"]) {
      state.feature = {
        ...structuredClone(INSTANCE_READY),
        execution: "unavailable",
        reason,
      };
      if (reason === "agents-none") state.feature.synths.allowed = 0;
      await page.reload();
      await expect(page.getByTestId("telegram-instance-notice")).toBeVisible();
      for (const id of [OWN_ID, SHARED_ID])
        await expect(
          instanceRow(page, id).getByRole("button", {
            name: strings.action.connect,
          }),
        ).toHaveCount(0);
    }
  });

  test("a synth's page shows its bot, current access, and rename and delete effects", async ({
    page,
  }) => {
    const state = await mockInstanceTelegram(page);
    state.bots = [
      bot({ agent_kind: "instance", agent_ref: OWN_ID, agent_name: "Mira" }),
    ];
    await page.goto(
      `/workspace/instances?instance=${OWN_ID}&tab=settings&section=telegram`,
    );
    await expect(
      page.getByRole("link", { name: strings.action.open, exact: true }),
    ).toBeVisible();
    await page.goto(`/workspace/instances?instance=${OWN_ID}&tab=settings`);
    await page.getByRole("button", { name: /^Name / }).click();
    await expect(
      page
        .getByRole("dialog")
        .getByText(strings.page.renameNote({ name: "Mira" })),
    ).toBeVisible();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    await page.getByRole("button", { name: /^Delete… / }).click();
    await expect(
      page
        .getByRole("dialog")
        .getByText(strings.page.deleteNote({ name: "Mira", count: 1 })),
    ).toBeVisible();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    state.instances.shift();
    await page.goto(DEEP_LINK);
    await expect(instanceRow(page)).toContainText(
      strings.state.noAccess({ name: "Mira" }),
    );
  });

  test("the owner's setting offers three choices and disables a connection for the people it is shared with", async ({
    page,
  }) => {
    const state = await mockInstanceTelegram(page);
    state.bots = [
      bot({ agent_kind: "instance", agent_ref: OWN_ID, agent_name: "Mira" }),
    ];
    await page.goto(
      `/workspace/instances?instance=${OWN_ID}&tab=settings&section=telegram`,
    );
    await expect(
      page.getByRole("radio", { name: "Yes", exact: true }),
    ).toBeChecked();
    await page
      .getByRole("radio", { name: strings.policy.protected.title, exact: true })
      .check();
    await page
      .getByRole("button", { name: strings.policy.save, exact: true })
      .click();
    await expect.poll(() => state.policy).toBe("protected");
    await page.getByRole("radio", { name: "No", exact: true }).check();
    await page
      .getByRole("button", { name: strings.policy.save, exact: true })
      .click();
    await expect(page.getByRole("dialog")).toContainText(
      "1 bot stops answering now",
    );
    await page
      .getByRole("dialog")
      .getByRole("button", { name: strings.policy.offConfirm.button })
      .click();
    await expect.poll(() => state.policy).toBe("off");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page.goto(DEEP_LINK);
    await expect(instanceRow(page)).toContainText(
      "You turned Telegram off for Mira. Your bot is kept and works again when Telegram is turned on.",
    );
    state.bots = [];
    state.instances[0] = telegramInstance({
      access: "shared",
      owner_id: "default",
    });
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "colleague",
          email: "colleague@example.test",
          system_role: "user",
          needs_setup: false,
        },
      }),
    );
    await page.reload();
    await expect(instanceRow(page)).toContainText(
      strings.state.notAllowedConnect({ name: "Mira" }),
    );
    await expect(
      instanceRow(page).getByRole("button", { name: strings.action.connect }),
    ).toHaveCount(0);
  });

  test("deleted instance notices are acknowledged once only while visible and stay until Settings closes", async ({
    page,
  }) => {
    const state = await mockInstanceTelegram(page);
    state.removed = [
      {
        id: "deleted-event",
        reason: "agent-deleted",
        agent_kind: "instance",
        agent_ref: OWN_ID,
        agent_name: "Mira",
        bot_username: "fixture_bot",
        at: new Date().toISOString(),
      },
    ];
    state.answers["POST /removed/deleted-event/seen"] = () => {
      state.removed = [];
      return [204, null];
    };
    await page.addInitScript(() =>
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        get: () => "hidden",
      }),
    );
    await page.goto(DEEP_LINK);
    const notice = page.getByText(
      strings.notice.agentDeleted({ name: "Mira" }),
    );
    await expect(notice).toBeVisible();
    expect(
      state.calls.filter((call) => call.path.endsWith("/seen")),
    ).toHaveLength(0);
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        get: () => "visible",
      });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await expect
      .poll(
        () => state.calls.filter((call) => call.path.endsWith("/seen")).length,
      )
      .toBe(1);
    await expect(notice).toBeVisible();
    await page.reload();
    await expect(section(page)).toBeVisible();
    await expect(notice).toHaveCount(0);
    expect(
      state.calls.filter((call) => call.path.endsWith("/seen")),
    ).toHaveLength(1);
  });
});

test.describe("channel labels @phone", () => {
  test.beforeEach(async ({ page }) => {
    await page.route(/\/api\/agent-instances(?:\?.*)?$/, (route) =>
      route.fulfill({
        json: {
          instances: [],
          unfinished: [],
          loaded_at: "2026-01-01T12:00:00Z",
        },
      }),
    );
  });
  const start = "/workspace/chats/new?settings=list";
  const row = (page: Page, name: string) =>
    page
      .getByRole("navigation", { name: "Sections of Settings" })
      .getByRole("button", { name, exact: true });
  async function onlyTelegram(page: Page) {
    const dialog = page.getByRole("dialog").first();
    await expect(
      dialog.getByRole("heading", { name: "Telegram", exact: true }).first(),
    ).toBeVisible();
    await expect(
      dialog.getByRole("heading", { name: "Channels", exact: true }),
    ).toHaveCount(0);
    await expect(
      dialog.getByText(enUS.settings.channels.description),
    ).toHaveCount(0);
    await expect(dialog.getByText(enUS.channels.unavailable)).toHaveCount(0);
  }
  for (const ready of [true, false]) {
    for (const slow of [true, false]) {
      test(`Telegram ${ready ? "connected" : "not set up"} when the list is ${slow ? "slow" : "unavailable"}`, async ({
        page,
      }) => {
        await mockTelegram(
          page,
          ready
            ? { bots: [bot()] }
            : {
                telegram: {
                  enabled: false,
                  bots: "unavailable",
                  reason: "off",
                },
              },
        );
        let release!: () => void;
        const pending = new Promise<void>((resolve) => {
          release = resolve;
        });
        await page.route("**/api/channels/providers", async (route) => {
          if (!slow) return route.fulfill({ status: 503, json: {} });
          await pending;
          return route.fulfill({ json: { enabled: true, providers: [] } });
        });
        const read = page.waitForRequest("**/api/channels/providers");
        const accounts = page.waitForResponse("**/api/channels/connections");
        await page.goto(start);
        await read;
        if (!slow) await accounts;
        const telegram = row(page, "Telegram");
        await expect(telegram).toContainText(
          ready ? "1 bot connected" : "Not set up for your company",
        );
        await expectPressableTarget(telegram, 36);
        await pressControl(page, telegram);
        await expect(
          ready ? section(page) : page.getByText(strings.unavailable.notSetUp),
        ).toBeVisible();
        await onlyTelegram(page);
        release();
        await accounts;
        await onlyTelegram(page);
      });
    }
  }
  test("personal Telegram bindings remain manageable apart from managed bots", async ({
    page,
  }) => {
    await mockTelegram(page, {
      telegram: { enabled: false, bots: "unavailable", reason: "off" },
    });
    await page.route("**/api/channels/providers", (route) =>
      route.fulfill({
        json: {
          enabled: true,
          providers: [
            {
              provider: "telegram",
              enabled: true,
              configured: true,
              display_name: "Telegram",
              auth_mode: "deep_link",
              connection_status: "connected",
            },
          ],
        },
      }),
    );
    await page.route("**/api/channels/connections", (route) =>
      route.fulfill({
        json: {
          connections: [true, false].map((personal) => ({
            id: personal ? "personal" : "managed",
            provider: "telegram",
            personal_binding: personal,
            status: "connected",
            workspace_name: personal ? "River" : "Harbor",
          })),
        },
      }),
    );
    await page.goto(start);
    await expectPressableTarget(row(page, "Telegram"), 36);
    await pressControl(page, row(page, "Telegram"));
    await expect(
      page.getByRole("button", { name: /Disconnect.*River/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Disconnect.*Harbor/ }),
    ).toHaveCount(0);
    await onlyTelegram(page);
  });
  test("a known Slack account keeps Channels available for another attempt", async ({
    page,
  }) => {
    await mockTelegram(page, { bots: [bot()] });
    let recover = false;
    await page.route("**/api/channels/providers", (route) =>
      recover
        ? route.fulfill({ json: { enabled: true, providers: [] } })
        : route.fulfill({ status: 503, json: {} }),
    );
    await page.route("**/api/channels/connections", (route) =>
      route.fulfill({
        json: {
          connections: [
            {
              id: "saved",
              provider: "slack",
              status: "connected",
              workspace_name: "Central",
            },
          ],
        },
      }),
    );
    await page.goto(start);
    const channels = row(page, "Channels");
    await expect(channels).toBeVisible({ timeout: 20000 });
    await pressControl(page, channels);
    const error = page.getByText(enUS.channels.unavailable, { exact: true });
    await expect(error).toBeVisible({ timeout: 20000 });
    await expect(page.getByText("The apps could not be loaded.")).toHaveCount(
      0,
    );
    const again = error
      .locator("..")
      .getByRole("button", { name: "Try again", exact: true });
    await expectPressableTarget(
      again,
      (await page.evaluate(() => matchMedia("(pointer: coarse)").matches))
        ? 44
        : 36,
    );
    recover = true;
    const retried = page.waitForResponse("**/api/channels/providers");
    await pressControl(page, again);
    expect((await retried).ok()).toBe(true);
    await expect(error).toHaveCount(0);
    await expect(
      (page.viewportSize()?.width ?? 0) >= 768
        ? channels
        : page.getByRole("heading", { name: "Channels", exact: true }).first(),
    ).toBeFocused();
    await expect(
      page.getByRole("button", { name: /Disconnect.*Central/ }),
    ).toBeVisible();
  });
});

for (const [width, height] of threeSizes) {
  const phone = width < 768;

  test(`a bot's synth opens from Settings at ${width}px${phone ? " @phone" : ""}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(phone !== !!isMobile, "A phone size runs on the phones");
    await page.setViewportSize({ width, height });
    const state = await mockInstanceTelegram(page);
    state.bots = [
      bot({
        agent_kind: "instance",
        agent_ref: OWN_ID,
        agent_name: "Mira",
        health: "policy_off",
      }),
    ];
    await page.goto("/workspace/files");
    await openSettingsFromMenu(page);
    await openSettingsSection(page, strings.sectionLabel);
    await page
      .getByRole("link", { name: strings.action.changePolicy, exact: true })
      .click();
    await expect(page).toHaveURL(
      new RegExp(`instance=${OWN_ID}&tab=settings&section=telegram$`),
    );
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
}
