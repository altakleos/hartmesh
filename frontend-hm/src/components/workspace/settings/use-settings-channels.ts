import {
  useChannelConnections,
  useChannelProviders,
} from "@/core/channels/hooks";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";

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

/** Share one catalog and account list between Settings navigation and its page. */
export function useSettingsChannels(onPage: boolean) {
  const { known: telegramKnown } = useTelegram();
  const catalog = useChannelProviders();
  const providers = catalog.enabled
    ? catalog.providers.filter((provider) => provider.enabled)
    : [];
  // Outside the page, read accounts only if an orphan binding could
  // change the Telegram label. A disabled catalog also disables unlink.
  const hasOtherProvider = providers.some(
    (item) => !catalog.error && item.provider !== "telegram",
  );
  const readAccounts =
    (catalog.enabled || !!catalog.error) &&
    (onPage || (telegramKnown && !hasOtherProvider));
  const accounts = useChannelConnections(readAccounts);
  const groups = channelGroups(
    providers,
    // A retry can clear a catalog error before the new answer arrives.
    // Keep known accounts visible through that wait, but never when disabled.
    (readAccounts || catalog.isLoading) && !accounts.error
      ? accounts.connections
      : [],
  );
  const loading = catalog.isLoading || (readAccounts && accounts.isLoading);
  const error = catalog.error ?? (readAccounts ? accounts.error : null);
  // Keep the component owning an open confirmation through a failed refresh.
  // A cached provider alone cannot establish that a channel is still available.
  if (catalog.error) {
    for (const group of groups.values())
      group.hidden = !group.connections.length;
  }
  const telegramOnly =
    telegramKnown &&
    !Array.from(groups).some(
      ([id, group]) => !group.hidden && id !== "telegram",
    );
  const retryProviders =
    catalog.error && !telegramOnly ? catalog.refetch : undefined;
  return {
    telegramKnown,
    telegramOnly,
    groups,
    loading,
    error,
    retryProviders,
  };
}
