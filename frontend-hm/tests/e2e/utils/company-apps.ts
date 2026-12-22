import type { Page, Route } from "@playwright/test";

import { mockLangGraphAPI } from "./mock-api";

export interface CompanyApp {
  provider: string;
  display_name: string;
  picture_url?: string;
  enabled?: boolean;
  configured?: boolean;
  running?: boolean;
  switched_on?: boolean;
  connected_count?: number;
  unverified?: boolean;
  withdrawn?: boolean;
  switched_by?: string;
  switched_at?: string;
  bot_name?: string;
  open?: string;
  find?: { en: string; zh: string };
  guide?: Record<string, unknown>;
}

const KEYS = [
  { name: "bot_token", type: "password", label: "Bot token", required: true },
  { name: "app_token", type: "password", label: "App token", required: true },
];

/** One installation whose administrators switch its chat apps on and off. */
export async function companyApps(
  page: Page,
  options: {
    admin?: boolean;
    zh?: boolean;
    apps?: CompanyApp[];
    accounts?: Record<string, unknown>[];
    telegram?: Record<string, unknown> | null;
    counts?: Record<string, unknown>;
    bots?: Record<string, unknown>[];
    features?: Record<string, unknown>;
  } = {},
) {
  const state = {
    admin: options.admin ?? true,
    apps: options.apps ?? [],
    accounts: options.accounts ?? [],
    telegramOn: true,
    counts: options.counts ?? {},
    bots: options.bots ?? [],
    calls: [] as string[],
    /** Holds or refuses the next changes of a switch. */
    onSwitch: async (_route: Route): Promise<boolean> => false,
  };
  const telegram =
    options.telegram === undefined
      ? { enabled: true, bots: "ready", reason: null }
      : options.telegram;
  mockLangGraphAPI(page, { features: { telegram } });
  await page.addInitScript(
    (value) => {
      document.cookie = `locale=${value}; path=/`;
    },
    options.zh ? "zh-CN" : "en-US",
  );
  await page.route("**/api/features", async (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        telegram:
          telegram && !state.telegramOn
            ? { enabled: true, bots: "unavailable", reason: "off" }
            : telegram,
        branding: { provider: { display_name: "Harbor Support" } },
        ...options.features,
      },
    }),
  );
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: state.admin ? "default" : "member",
        email: "person@example.test",
        system_role: state.admin ? "admin" : "user",
        needs_setup: false,
      },
    }),
  );
  const view = (app: CompanyApp): Record<string, unknown>[] => {
    const configured = app.configured ?? true;
    const on = configured && (app.switched_on ?? true);
    const all = {
      enabled: !app.withdrawn,
      auth_mode: "binding_code",
      connection_status: "not_connected",
      ...app,
      configured,
      switched_on: on,
      running: on && (app.running ?? true),
      connectable: on && (app.running ?? true),
    };
    if (state.admin)
      return [{ connected_count: 0, credential_fields: KEYS, ...all }];
    const own = state.accounts.some((row) => row.provider === app.provider);
    const hidden = ["connected_count", "switched_by", "switched_at"];
    return configured || own
      ? [
          Object.fromEntries(
            Object.entries(all).filter(([field]) => !hidden.includes(field)),
          ),
        ]
      : [];
  };
  await page.route("**/api/channels/providers", (route) => {
    state.calls.push("GET /api/channels/providers");
    // Said to a person, of an app without keys that is left out.
    const notSetUp =
      !state.admin && state.apps.some((app) => !view(app).length);
    return route.fulfill({
      json: {
        enabled: true,
        providers: state.apps.flatMap(view),
        ...(notSetUp ? { not_set_up: true } : {}),
      },
    });
  });
  await page.route("**/api/channels/connections", (route) =>
    route.fulfill({ json: { connections: state.accounts } }),
  );
  const wanted = (route: Route) =>
    (route.request().postDataJSON() as { switched_on: boolean }).switched_on;
  const note = (route: Route) =>
    state.calls.push(
      `${route.request().method()} ${new URL(route.request().url()).pathname}`,
    );
  await page.route("**/api/channels/*/switch", async (route) => {
    note(route);
    if (await state.onSwitch(route)) return;
    const id = new URL(route.request().url()).pathname.split("/").at(-2);
    state.apps.find((app) => app.provider === id)!.switched_on = wanted(route);
    return route.fulfill({ json: { switched_on: wanted(route) } });
  });
  await page.route("**/api/telegram-bots", (route) =>
    route.fulfill({
      json: {
        switched_on: state.telegramOn,
        bots: state.bots,
        limits: { per_person: 10, used: state.bots.length },
        settings: null,
        quick_setup: {
          available: false,
          manager_link_id: null,
          manager_username: null,
        },
        pending_creation: null,
        removed_bots: [],
        policies: [],
        read_by_others: [],
      },
    }),
  );
  await page.route("**/api/telegram-bots/admin/summary", (route) => {
    note(route);
    return route.fulfill({
      status: state.admin ? 200 : 403,
      json: state.admin
        ? {
            switched_on: state.telegramOn,
            enabled: telegram?.enabled ?? false,
            reason: null,
            bots: 1,
            people: 1,
            polling: 1,
            failing: 0,
            held: 0,
            limits: { per_person: 10, deployment: 200 },
            voice: "unavailable",
            voice_provider: null,
            ...state.counts,
          }
        : {},
    });
  });
  await page.route("**/api/telegram-bots/admin/switch", async (route) => {
    note(route);
    if (await state.onSwitch(route)) return;
    state.telegramOn = wanted(route);
    return route.fulfill({ json: { switched_on: state.telegramOn } });
  });
  return state;
}

export function account(provider = "slack") {
  return {
    id: "first",
    provider,
    status: "connected",
    external_account_name: "Robin Vale",
    workspace_name: "Juniper Studio",
    connected_at: "2026-12-03T12:00:00Z",
  };
}
