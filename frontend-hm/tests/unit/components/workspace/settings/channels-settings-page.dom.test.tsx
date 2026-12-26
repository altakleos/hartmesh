import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  known: true,
  installed: false,
  directoryError: null as Error | null,
  enabled: true,
  error: null as Error | null,
  unlink: rs.fn(),
  disable: rs.fn(),
  connections: [] as {
    id: string;
    provider: string;
    status: string;
    workspace_name: string;
  }[],
  providers: [] as {
    provider: string;
    enabled: boolean;
    configured?: boolean;
    connectable?: boolean;
    display_name?: string;
  }[],
}));

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { system_role: "user" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useTelegram: () => ({ known: state.known }),
}));
rs.mock("@/core/product/context", () => ({
  useProductIdentity: () => ({ mode: state.installed ? "pack" : "default" }),
}));
rs.mock("@/core/channels/hooks", () => ({
  useChannelProviders: () => ({
    enabled: state.enabled,
    providers: state.providers,
    isLoading: false,
    error: state.directoryError,
  }),
  useChannelConnections: () => ({
    connections: state.connections,
    isLoading: false,
    error: state.error,
  }),
  useConfigureChannelProvider: () => ({ mutate: rs.fn(), isPending: false }),
  useConnectChannelProvider: () => ({
    connect: rs.fn(),
    isPending: () => false,
  }),
  useDisconnectChannelConnection: () => ({
    mutate: state.unlink,
    isPending: false,
  }),
  useDisconnectChannelProvider: () => ({
    mutate: state.disable,
    isPending: false,
  }),
}));
rs.mock("@/components/workspace/telegram/bots-section", () => ({
  TelegramBotsSection: () => <div>the Telegram section</div>,
}));

import { ChannelsSettingsPage } from "@/components/workspace/settings/channels-settings-page";
import { useSettingsChannels } from "@/components/workspace/settings/use-settings-channels";
import { I18nContext } from "@/core/i18n/context";
import { channelsTranslations } from "@/core/i18n/locales/channels";
import { enUS } from "@/core/i18n/locales/en-US";
import { DEFAULT_PRODUCT_NAME } from "@/core/product";

const channelCopy = channelsTranslations("en-US", DEFAULT_PRODUCT_NAME);

function Page() {
  const channels = useSettingsChannels(true);
  return <ChannelsSettingsPage {...channels} />;
}

const page = () => (
  <I18nContext.Provider
    value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
  >
    <Page />
  </I18nContext.Provider>
);
const renderPage = () => render(page());

afterEach(() => {
  cleanup();
  state.unlink.mockClear();
  state.known = true;
  state.installed = false;
  state.directoryError = null;
  state.enabled = true;
  state.error = null;
  state.providers = [];
  state.connections = [];
});

describe("ChannelsSettingsPage", () => {
  it("keeps a failed directory on the installed app page even with Telegram known", () => {
    state.installed = true;
    state.enabled = false;
    state.directoryError = new Error("Unavailable");
    state.connections = [
      {
        id: "saved",
        provider: "slack",
        status: "connected",
        workspace_name: "Central",
      },
    ];
    const { result } = renderHook(() => useSettingsChannels(true));
    expect(result.current.shared).toBe(true);
    expect(result.current.telegramOnly).toBe(false);
    expect(result.current.groups.get("slack")?.provider?.withdrawn).toBe(false);
    expect(result.current.groups.get("slack")?.connections).toHaveLength(1);
  });

  it("marks the channel group as one card even with multiple accounts", () => {
    state.providers = [{ provider: "example", enabled: true }];
    state.connections = ["West", "East"].map((name) => ({
      id: name,
      provider: "example",
      status: "connected",
      workspace_name: name,
    }));
    renderPage();
    const group = screen.getByRole("region", { name: "example" });
    expect(group.getAttribute("data-theme-part")).toBe("card");
    expect(group.querySelector('[data-theme-part="card"]')).toBeNull();
  });

  it("shows the Telegram section and not the sentence that channels are off", () => {
    renderPage();
    screen.getByText("the Telegram section");
    expect(screen.queryByText(enUS.settings.channels.disabled)).toBeNull();
  });

  it("keeps the old page without an answer about Telegram", () => {
    state.known = false;
    renderPage();
    expect(screen.queryByText("the Telegram section")).toBeNull();
    screen.getByText(enUS.settings.channels.disabled);
  });

  it("keeps the Telegram section mounted when the providers arrive", () => {
    const { rerender } = renderPage();
    const section = screen.getByText("the Telegram section");
    expect(screen.queryByText(enUS.settings.channels.title)).toBeNull();

    state.providers = [{ provider: "slack", enabled: true }];
    rerender(page());
    screen.getByText(enUS.settings.channels.title);
    expect(screen.getByText("the Telegram section")).toBe(section);
  });
});

it("keeps personal unlink available for a provider missing from the catalog", () => {
  state.connections = [
    {
      id: "current",
      provider: "slack",
      workspace_name: "North",
      status: "connected",
    },
  ];
  renderPage();
  fireEvent.click(screen.getByRole("button", { name: /Disconnect.*North/ }));
  expect(state.unlink.mock.calls[0]?.[0]).toBe("current");
  expect(state.disable).not.toHaveBeenCalled();
});

it("does not infer a missing binding when personal accounts fail to load", () => {
  state.error = new Error("unavailable");
  state.providers = [
    {
      provider: "slack",
      display_name: "Slack",
      enabled: true,
      configured: true,
      connectable: true,
    },
  ];
  renderPage();
  screen.getByText(channelCopy.unavailableShort);
  expect(screen.queryByText(channelCopy.notConnected)).toBeNull();
  expect(
    screen.queryByRole("button", { name: channelCopy.connect }),
  ).toBeNull();
});

it("keeps managed Telegram alone when the catalog is globally disabled", () => {
  state.enabled = false;
  state.providers = [
    {
      provider: "slack",
      enabled: true,
      configured: true,
      display_name: "Slack",
    },
  ];
  state.connections = [
    {
      id: "stale",
      provider: "slack",
      status: "connected",
      workspace_name: "North",
    },
  ];
  renderPage();
  screen.getByText("the Telegram section");
  expect(screen.queryByText(enUS.settings.channels.title)).toBeNull();
  expect(screen.queryByRole("region", { name: /slack/i })).toBeNull();
});

it("retains personal Telegram controls without a second Channels heading", () => {
  state.providers = [
    {
      provider: "telegram",
      enabled: true,
      configured: true,
      display_name: "Telegram",
    },
  ];
  state.connections = [
    {
      id: "personal",
      provider: "telegram",
      status: "connected",
      workspace_name: "West",
    },
  ];
  const { rerender } = renderPage();
  screen.getByText("the Telegram section");
  expect(screen.queryByText(enUS.settings.channels.title)).toBeNull();
  const card = screen.getByRole("region", { name: "Telegram" });
  state.providers.push({ provider: "slack", enabled: true });
  rerender(page());
  screen.getByText(enUS.settings.channels.title);
  expect(screen.getByRole("region", { name: "Telegram" })).toBe(card);
  state.providers = [];
  rerender(page());
  expect(screen.queryByText(enUS.settings.channels.title)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Disconnect.*West/ }));
  expect(state.unlink.mock.calls[0]?.[0]).toBe("personal");
});
