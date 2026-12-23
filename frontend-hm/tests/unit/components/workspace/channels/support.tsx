import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render } from "@testing-library/react";

import { channelHeading } from "@/components/workspace/channels/labels";
import { SlackReturn } from "@/components/workspace/channels/slack-return";
import { ChannelsSettingsPage } from "@/components/workspace/settings/channels-settings-page";
import {
  onSettingsPopState,
  syncSettingsLocation,
  useSettingsDialog,
} from "@/components/workspace/settings/settings-dialog-store";
import { useSettingsChannels } from "@/components/workspace/settings/use-settings-channels";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type { AdminSummary, Bot } from "@/core/telegram-bots/api";

import { bot, listOf } from "../telegram/support";

export function app(overrides: Partial<ChannelProvider> = {}): ChannelProvider {
  return {
    provider: "slack",
    display_name: "Slack",
    enabled: true,
    configured: true,
    running: true,
    connectable: true,
    switched_on: true,
    connected_count: 4,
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
    ...overrides,
  };
}

export function account(
  overrides: Partial<ChannelConnection> = {},
): ChannelConnection {
  return {
    id: "first",
    provider: "slack",
    status: "connected",
    external_account_name: "Robin Vale",
    workspace_name: "Juniper Studio",
    connected_at: "2026-12-03T12:00:00Z",
    scopes: [],
    metadata: {},
    ...overrides,
  };
}

export function summary(overrides: Partial<AdminSummary> = {}): AdminSummary {
  return {
    switched_on: true,
    enabled: true,
    reason: null,
    bots: 3,
    people: 2,
    polling: 2,
    failing: 1,
    held: 0,
    limits: { per_person: 10, deployment: 200 },
    voice: "unavailable",
    voice_provider: null,
    ...overrides,
  };
}

export const READY = { enabled: true, bots: "ready", reason: null };
export const PAUSED = { enabled: true, bots: "unavailable", reason: "off" };
export const PROVIDER_OFF = {
  enabled: false,
  bots: "unavailable",
  reason: "off",
};

/** One installation, answering as the Gateway does for the reader's role. */
export class Installation {
  admin = true;
  apps: ChannelProvider[] = [];
  accounts: ChannelConnection[] = [];
  telegram: Record<string, unknown> | null = READY;
  bots: Bot[] = [];
  summary = summary();
  people: { id: string; name: string; email: string; active?: boolean }[] = [];
  receipt: string | null = null;
  calls: string[] = [];
  /** Replaces the answer to `METHOD path`; a thrown error loses it. */
  answers: Record<string, () => Response | Promise<Response>> = {};

  private view(item: ChannelProvider) {
    if (this.admin) return item;
    const own = this.accounts.some((row) => row.provider === item.provider);
    if (!item.configured && !own) return undefined;
    const hidden = [
      "connected_count",
      "switched_by",
      "switched_at",
      "unverified",
      "credential_values",
    ];
    return Object.fromEntries(
      Object.entries(item).filter(([field]) => !hidden.includes(field)),
    );
  }

  private answer(key: string, body?: { switched_on?: boolean }) {
    const json = (value: unknown, status = 200) =>
      new Response(JSON.stringify(value), { status });
    const custom = this.answers[key];
    if (custom) return custom();
    const [, id] = /^PUT \/api\/channels\/(\w+)\/switch$/.exec(key) ?? [];
    if (id) {
      const target = this.apps.find((item) => item.provider === id)!;
      target.switched_on = body!.switched_on;
      target.running = body!.switched_on;
      return json({ switched_on: body!.switched_on });
    }
    const [, removed] =
      /^DELETE \/api\/channels\/(\w+)\/runtime-config$/.exec(key) ?? [];
    if (removed) {
      const target = this.apps.find((item) => item.provider === removed)!;
      Object.assign(target, {
        configured: false,
        running: false,
        switched_on: false,
        connected_count: 0,
      });
      // Of an app no longer offered, nothing is left to list.
      if (target.withdrawn)
        this.apps = this.apps.filter((item) => item !== target);
      return json(target);
    }
    if (key.startsWith("GET /api/v1/auth/users?")) {
      const ids = new URLSearchParams(key.split("?")[1]).getAll("ids");
      return json({
        users: this.people
          .filter(({ id }) => ids.includes(id))
          .map((person) => ({ active: true, ...person })),
      });
    }
    if (/^GET .*\/connect\/receipt$/.test(key))
      return json({ connection_id: this.receipt });
    switch (key) {
      case "GET /api/channels/providers":
        return json({
          enabled: true,
          providers: this.apps.flatMap((item) => this.view(item) ?? []),
          // Said to a person, of an app without keys that is left out.
          ...(!this.admin && this.apps.some((item) => !this.view(item))
            ? { not_set_up: true }
            : {}),
        });
      case "GET /api/channels/connections":
        return json({ connections: this.accounts });
      case "GET /api/features":
        return json({
          agents_api: { enabled: false },
          telegram: this.telegram,
          branding: { provider: { display_name: "Harbor" } },
        });
      case "GET /api/telegram-bots":
        return json({
          ...listOf(this.bots),
          switched_on: this.summary.switched_on,
        });
      case "GET /api/telegram-bots/admin/summary":
        return this.admin ? json(this.summary) : json({}, 403);
      case "PUT /api/telegram-bots/admin/switch":
        this.summary = { ...this.summary, switched_on: body!.switched_on };
        this.telegram = body!.switched_on ? READY : PAUSED;
        return json({ switched_on: body!.switched_on });
      default:
        return json({});
    }
  }

  fetch = (async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url}`;
    this.calls.push(key);
    return this.answer(
      key,
      typeof init?.body === "string"
        ? (JSON.parse(init.body) as { switched_on?: boolean })
        : undefined,
    );
  }) as unknown as typeof fetch;

  reads(path: string) {
    return this.calls.filter((call) => call === `GET ${path}`).length;
  }
}

let client: QueryClient;
export const queries = () => client;

function Page({ zh, admin }: { zh: boolean; admin: boolean }) {
  const { app: path } = useSettingsDialog();
  const channels = useSettingsChannels(true, path);
  const heading = path
    ? channelHeading(path, channels.groups, zh, admin, "HartMesh")
    : undefined;
  return (
    <section>
      <h2 tabIndex={-1}>{heading ?? "Settings"}</h2>
      <ChannelsSettingsPage
        {...channels}
        app={path}
        focusTitle={() =>
          document.querySelector<HTMLElement>("h2[tabindex]")?.focus()
        }
      />
    </section>
  );
}

export function openChannels(
  path: string,
  { zh = false, admin = true, returning = false } = {},
) {
  window.history.replaceState(
    null,
    "",
    `/workspace?settings=channels${path ? `&chat_app=${path}` : ""}${returning ? "&channel_return=1" : ""}`,
  );
  syncSettingsLocation();
  window.addEventListener("popstate", onSettingsPopState);
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: zh ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: zh ? zhCN : enUS,
        }}
      >
        <FileActionLifetimeProvider>
          <Page zh={zh} admin={admin} />
          {returning && <SlackReturn />}
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}

export function closeChannels() {
  cleanup();
  client?.clear();
  window.removeEventListener("popstate", onSettingsPopState);
  sessionStorage.clear();
  window.history.replaceState(null, "", "/workspace");
  act(() => syncSettingsLocation());
}

export { bot };
