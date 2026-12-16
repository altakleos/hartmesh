import {
  useChannelConnections,
  useChannelProviders,
} from "@/core/channels/hooks";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";

export type Group = {
  provider?: ChannelProvider;
  connections: ChannelConnection[];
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
  const readAccounts = onPage
    ? catalog.enabled || !!catalog.error
    : telegramKnown && catalog.enabled && !catalog.error && !providers.length;
  const accounts = useChannelConnections(readAccounts);
  const groups = channelGroups(
    providers,
    readAccounts && !accounts.error ? accounts.connections : [],
  );
  const loading = catalog.isLoading || (readAccounts && accounts.isLoading);
  const error = catalog.error ?? (readAccounts ? accounts.error : null);
  const telegramOnly = telegramKnown && !loading && !error && !groups.size;
  return { telegramKnown, telegramOnly, groups, loading, error };
}
