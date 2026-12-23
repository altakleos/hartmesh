import { useLayoutEffect, useRef } from "react";

import {
  useChannelConnections,
  useChannelProviders,
} from "@/core/channels/hooks";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useProductIdentity } from "@/core/product/context";

export type Group = {
  provider?: ChannelProvider;
  connections: ChannelConnection[];
  hidden?: boolean;
  bindingStatus?: "connected" | "revoked";
};

function channelGroups(
  providers: ChannelProvider[],
  connections: ChannelConnection[],
) {
  const groups = new Map<string, Group>();
  for (const provider of providers) {
    groups.set(provider.provider, { provider, connections: [] });
  }
  // People can still revoke their own binding after a provider disappears.
  for (const account of connections) {
    const existing = groups.get(account.provider);
    if (account.status !== "connected") {
      if (existing && account.status === "revoked")
        existing.bindingStatus ??= "revoked";
      continue;
    }
    const group: Group = existing ?? { connections: [] };
    group.bindingStatus = "connected";
    group.connections.push(account);
    groups.set(account.provider, group);
  }
  return groups;
}

/** For the page of an app the answer says nothing about. */
const APP_NAMES: Record<string, string | undefined> = {
  slack: "Slack",
  discord: "Discord",
  feishu: "Feishu",
  dingtalk: "DingTalk",
  wechat: "WeChat",
  wecom: "WeCom",
  qq: "QQ",
  buzz: "Buzz",
};
const missingProvider = (id: string, name: string): ChannelProvider => ({
  provider: id,
  display_name: name,
  configured: false,
  enabled: false,
  running: false,
  auth_mode: "",
  connection_status: "not_connected",
  credential_fields: [],
});

/** Share one catalog and account list between Settings navigation and its page. */
export function useSettingsChannels(onPage: boolean, app?: string) {
  const telegram = useTelegram();
  const installed = useProductIdentity()?.mode === "pack";
  const catalog = useChannelProviders();
  const pendingList = catalog.isLoading || !!catalog.error;
  const providers = catalog.enabled
    ? catalog.providers.filter(
        // Set up and neither: the provider's app, which it no longer offers.
        (provider) =>
          provider.enabled || provider.configured || provider.withdrawn,
      )
    : [];
  // Keep the local page (including open dialogs) during a failed refresh.
  // A shared app's live state still takes precedence over local settings.
  const local = !installed && !app && (telegram.known || catalog.enabled);
  let shared =
    (pendingList && !local) ||
    catalog.notSetUp ||
    providers.some(
      (item) =>
        item.provider !== "telegram" &&
        typeof item.running === "boolean" &&
        (item.personal_binding_enabled !== false || item.withdrawn),
    );
  const telegramKnown =
    telegram.known &&
    (telegram.enabled ||
      !installed ||
      providers.some((p) => p.provider === "telegram"));
  // Outside the page, read accounts only if an orphan binding could
  // change the Telegram label. A disabled catalog also disables unlink.
  const hasOtherProvider = providers.some(
    (item) => !catalog.error && item.provider !== "telegram",
  );
  const readAccounts =
    (catalog.enabled || !!catalog.error) &&
    (shared || onPage || (telegramKnown && !hasOtherProvider));
  const accounts = useChannelConnections(readAccounts);
  const groups = channelGroups(
    providers,
    // A retry can clear a catalog error before the new answer arrives.
    // Keep known accounts visible through that wait, but never when disabled.
    (readAccounts || catalog.isLoading) && (shared || !accounts.error)
      ? accounts.connections
      : [],
  );
  // On withdrawal the final DELETE can remove the provider from
  // the response. Keep the current page for its outcome, with no actions.
  const selected = app?.replace(/^company\//, "").split("/")[0];
  const selectedProvider = selected
    ? groups.get(selected)?.provider
    : undefined;
  const previous = useRef<ChannelProvider | undefined>(undefined);
  useLayoutEffect(() => {
    if (selectedProvider || previous.current?.provider !== selected)
      previous.current = selectedProvider;
  }, [selectedProvider, selected]);
  // Either read may complete first. Keep the same page until both settle.
  if (
    selected &&
    selected !== "telegram" &&
    previous.current?.provider === selected &&
    previous.current.running !== undefined
  )
    shared = true;
  for (const [id, group] of groups) {
    if (
      !group.provider &&
      id !== "telegram" &&
      (shared || group.connections.some((c) => c.personal_binding))
    ) {
      shared = true;
      group.provider = {
        ...missingProvider(id, id.charAt(0).toUpperCase() + id.slice(1)),
        withdrawn: !pendingList,
        connection_status: "connected",
      };
    }
  }
  if (selected && selected !== "telegram" && !groups.has(selected)) {
    const last =
      previous.current?.provider === selected &&
      previous.current.running !== undefined
        ? previous.current
        : undefined;
    // An address can name anything, also what every object has.
    const known = Object.hasOwn(APP_NAMES, selected)
      ? APP_NAMES[selected]
      : undefined;
    if (last || (known && shared && !pendingList)) {
      shared = true;
      groups.set(selected, {
        provider: {
          ...missingProvider(selected, last?.display_name ?? known!),
          picture_url: last?.picture_url,
          // The answer leaves out an app without keys. It says of one that is
          // no longer offered so, as long as anything of it is left.
          withdrawn: last?.withdrawn,
        },
        connections: [],
      });
    }
  }
  const loading = catalog.isLoading || (readAccounts && accounts.isLoading);
  const error = catalog.error ?? (readAccounts ? accounts.error : null);
  if (catalog.error && !shared) {
    // A cached provider keeps its dialog mounted but cannot offer new actions.
    for (const group of groups.values())
      group.hidden = !group.connections.length;
  }
  const telegramOnly =
    !(pendingList && installed) &&
    telegramKnown &&
    !(app && app !== "telegram" && catalog.error) &&
    !Array.from(groups).some(
      ([id, group]) => !group.hidden && id !== "telegram",
    );
  const retryProviders =
    catalog.error && !telegramOnly ? catalog.refetch : undefined;
  return {
    shared,
    telegramEnabled: telegram.enabled,
    pendingList,
    notSetUp: catalog.notSetUp,
    telegramKnown,
    telegramOnly,
    groups,
    loading,
    error,
    retryProviders,
  };
}
