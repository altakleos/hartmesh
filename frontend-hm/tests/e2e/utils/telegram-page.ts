import type { Page } from "@playwright/test";

import type { SynthDetail } from "../../../src/core/agent-instances/synths";
import type { Bot, BotList } from "../../../src/core/telegram-bots/api";
import { synthDetail } from "../../fixtures/synth";

import { companyApps } from "./company-apps";

export const TELEGRAM_PAGE = "/workspace/chats/new?settings=channels";
export const OWN = "a".repeat(32);
export const SHARED = "c".repeat(32);

export function telegramBot(overrides: Partial<Bot> = {}): Bot {
  return {
    id: "link-a",
    bot_id: 1,
    agent_kind: "lead_agent",
    agent_ref: "lead_agent",
    agent_name: "HartMesh",
    bot_username: "fixture_bot",
    bot_name: "HartMesh",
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
    policy: null,
    last_update_at: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

/** An installation with Telegram alone, an own synth and one of a colleague. */
export async function telegramPage(
  page: Page,
  options: {
    zh?: boolean;
    bots?: Bot[];
    settings?: BotList["settings"];
    policies?: BotList["policies"];
    synths?: SynthDetail[];
  } = {},
) {
  const state = {
    synths: options.synths ?? [
      synthDetail({ id: OWN, name: "Mira", owner_id: "default" }),
      synthDetail({
        id: SHARED,
        name: "Ada",
        access: "shared",
        owner_id: "colleague",
      }),
    ],
    /** Holds every read of one synth until it resolves. */
    detail: Promise.resolve(),
  };
  await companyApps(page, {
    // The account the pages start with, so that reading it starts nothing anew.
    admin: true,
    zh: options.zh,
    features: {
      agents_api: { enabled: true },
      agent_instances: {
        enabled: true,
        execution: "ready",
        reason: null,
        synths: { allowed: 8, in_use: 2, per_user: 3, mine: 1 },
      },
    },
  });
  await page.route("**/api/telegram-bots", (route) =>
    route.fulfill({
      json: {
        switched_on: true,
        bots: options.bots ?? [],
        limits: { per_person: 10, used: options.bots?.length ?? 0 },
        settings: options.settings ?? null,
        quick_setup: {
          available: false,
          manager_link_id: null,
          manager_username: null,
        },
        pending_creation: null,
        removed_bots: [],
        policies: options.policies ?? [],
        read_by_others: [],
      },
    }),
  );
  await page.route("**/api/telegram-bots/instances/*/policy", (route) =>
    route.fulfill({ json: { policy: "off", people: 2, connected: 1 } }),
  );
  await page.route("**/api/v1/auth/users**", (route) =>
    route.fulfill({
      json: {
        users: [
          {
            id: "colleague",
            name: "Alex",
            email: "alex@example.test",
            active: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/agent-instances**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith("/agent-instances")) {
      const filter = url.searchParams.get("filter");
      return route.fulfill({
        json: {
          instances: state.synths.filter(
            (synth) =>
              !filter || (filter === "mine") === (synth.access === "owner"),
          ),
          synths: { allowed: 8, in_use: 2, per_user: 3, mine: 1 },
          unfinished: [],
          loaded_at: "2026-01-01T12:00:00Z",
        },
      });
    }
    const answers: Record<string, unknown> = {
      notices: { new_for_me: 0, ownerless: null },
      definition: {
        revision: "d".repeat(64),
        brief: "Read and summarize.",
        settings: { description: "Helps with documents." },
      },
      lifecycle: { operations: [] },
      sharing: { owner_id: "default", people: [{ user_id: "colleague" }] },
      work: { work: [] },
      conversations: { conversations: [] },
    };
    const answer = answers[path.split("/").at(-1)!];
    if (answer) return route.fulfill({ json: answer });
    const synth = state.synths.find((entry) => path.endsWith(`/${entry.id}`));
    if (!synth) return route.fulfill({ status: 404, json: {} });
    await state.detail;
    return route.fulfill({ json: synth });
  });
  return state;
}

export const telegramRow = (page: Page, target: string) =>
  page.locator(`[data-telegram-target="${target}"]`);
