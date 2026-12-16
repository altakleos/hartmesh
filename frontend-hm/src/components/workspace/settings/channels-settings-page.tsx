"use client";

import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { TelegramBotsSection } from "@/components/workspace/telegram/bots-section";
import { TelegramSetupFromSettings } from "@/components/workspace/telegram/setup-host";
import {
  useChannelConnections,
  useChannelProviders,
  useDisconnectChannelConnection,
  useDisconnectChannelProvider,
} from "@/core/channels/hooks";
import {
  providerCanConnect,
  providerCanEditRuntimeConfig,
  providerNeedsRuntimeConfig,
} from "@/core/channels/provider-state";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

import { ChannelProviderIcon } from "../channels/channel-provider-icon";
import { useChannelConnectFlow } from "../channels/use-channel-connect-flow";

import { SettingsSection } from "./settings-section";

type Group = {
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
    if (provider.enabled)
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

function ChannelProviderItem({
  id,
  group,
  unavailable,
  onRemoved,
}: {
  id: string;
  group: Group;
  unavailable: boolean;
  onRemoved: () => void;
}) {
  const { t } = useI18n();
  const title = useRef<HTMLHeadingElement>(null);
  const flow = useChannelConnectFlow(title);
  const unlink = useDisconnectChannelConnection();
  const disable = useDisconnectChannelProvider();
  const [confirm, setConfirm] = useState(false);
  const [failed, setFailed] = useState(false);
  const cancel = useRef<HTMLButtonElement>(null);
  const { provider, connections } = group;
  const name = provider?.display_name ?? id;
  const pending = flow.isPending(id) || unlink.isPending || disable.isPending;
  const setup =
    !unavailable &&
    !!provider &&
    flow.isAdmin &&
    providerNeedsRuntimeConfig(provider);
  // Local chat still works after unlink, but notification delivery needs a binding.
  const restoreNotifications =
    !unavailable &&
    provider?.personal_binding_enabled === false &&
    provider.proactive_notifications === true &&
    group.bindingStatus === "revoked" &&
    provider.enabled &&
    provider.configured &&
    provider.connectable !== false &&
    !provider.unavailable_reason;
  const connect =
    !unavailable &&
    !!provider &&
    (providerCanConnect(provider) ||
      (provider.personal_binding_enabled === true &&
        provider.connectable === true &&
        !provider.unavailable_reason));
  const configured =
    !unavailable && provider && provider.configured && flow.isAdmin;
  const local = provider?.personal_binding_enabled === false;
  const status =
    unavailable || !provider || provider.unavailable_reason
      ? t.channels.unavailableShort
      : !provider.configured
        ? t.channels.unconfigured
        : connections.length ||
            (local && provider.connection_status === "connected")
          ? t.channels.connected
          : t.channels.notConnected;
  return (
    <section
      aria-label={name}
      className="grid min-w-0 gap-3 rounded-lg border p-4 [overflow-wrap:anywhere]"
    >
      <div className="flex flex-wrap items-center gap-2">
        <ChannelProviderIcon provider={id} className="size-5" />
        <h3 ref={title} tabIndex={-1} className="font-medium">
          {name}
        </h3>
        <span className="text-muted-foreground text-sm">{status}</span>
      </div>
      {provider && (
        <p className="text-muted-foreground text-sm">
          {t.channels.descriptions[id] ?? name}
        </p>
      )}
      {provider && !provider.configured && !flow.isAdmin && (
        <p className="text-sm">{t.channels.askAdmin}</p>
      )}
      {connections.map((account) => {
        const label =
          [
            account.external_account_name ?? account.external_account_id,
            account.workspace_name ?? account.workspace_id,
          ]
            .filter(Boolean)
            .join(" · ") || account.id;
        return (
          <div
            key={account.id}
            className="flex flex-wrap items-center justify-between gap-2 border-t pt-3"
          >
            <span className="min-w-0 text-sm">{label}</span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={pending}
              aria-label={t.channels.unlink(label)}
              onClick={() => {
                unlink.mutate(account.id, {
                  onSuccess: () => {
                    onRemoved();
                    toast.success(t.channels.revoked);
                  },
                  onError: () => toast.error(t.channels.unconfirmed),
                });
              }}
            >
              {t.channels.disconnect}
            </Button>
          </div>
        );
      })}
      {provider && (
        <div className="flex flex-wrap gap-2">
          {(connect || setup || restoreNotifications) && (
            <Button
              type="button"
              size="sm"
              disabled={pending}
              onClick={(event) => {
                if (setup) flow.openSetup(provider, event.currentTarget);
                else void flow.startConnect(provider, event.currentTarget);
              }}
            >
              {restoreNotifications
                ? t.channels.restoreNotifications
                : connections.length
                  ? t.channels.connectAnother
                  : provider.connection_status === "revoked"
                    ? t.channels.reconnect
                    : t.channels.connect}
            </Button>
          )}
          {configured && providerCanEditRuntimeConfig(provider) && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={pending}
              onClick={(event) => flow.openSetup(provider, event.currentTarget)}
            >
              {t.channels.modify}
            </Button>
          )}
          {configured && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="text-bad h-auto max-w-full whitespace-normal"
              disabled={pending}
              onClick={() => {
                setFailed(false);
                setConfirm(true);
              }}
            >
              {t.channels.disable(name)}
            </Button>
          )}
        </div>
      )}
      {configured && (
        <Dialog open={confirm} onOpenChange={setConfirm}>
          <DialogContent
            className="[overflow-wrap:anywhere]"
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              cancel.current?.focus();
            }}
          >
            <DialogHeader>
              <DialogTitle>{t.channels.disableTitle(name)}</DialogTitle>
              <DialogDescription>
                {t.channels.disableImpact(name)}
              </DialogDescription>
            </DialogHeader>
            {failed && (
              <p role="alert" className="text-bad text-sm">
                {t.channels.unconfirmed}
              </p>
            )}
            <DialogFooter>
              <Button
                ref={cancel}
                type="button"
                variant="outline"
                onClick={() => setConfirm(false)}
              >
                {t.common.cancel}
              </Button>
              <Button
                type="button"
                variant="destructive"
                className="h-auto max-w-full whitespace-normal"
                disabled={pending}
                onClick={() =>
                  disable.mutate(id, {
                    onSuccess: () => {
                      setConfirm(false);
                      onRemoved();
                      toast.success(t.channels.disabled);
                    },
                    onError: () => setFailed(true),
                  })
                }
              >
                {t.channels.disable(name)}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {flow.dialogs}
    </section>
  );
}

export function ChannelsSettingsPage() {
  const { t } = useI18n();
  const providers = useChannelProviders();
  const accounts = useChannelConnections();
  const { known: telegramKnown } = useTelegram();
  const groups = channelGroups(
    providers.providers,
    accounts.error ? [] : accounts.connections,
  );
  const loading = providers.isLoading || accounts.isLoading;
  const error = providers.error ?? accounts.error;
  const heading = useRef<HTMLHeadingElement>(null);
  const telegramOnly = telegramKnown && groups.size === 0 && !error;
  // The managed Telegram section must stay mounted while the catalog loads.
  return (
    <div className="space-y-8">
      {telegramKnown && (
        <>
          <TelegramBotsSection />
          <TelegramSetupFromSettings />
        </>
      )}
      {telegramOnly ? null : (
        <SettingsSection
          title={
            <h2 ref={heading} tabIndex={-1}>
              {t.settings.channels.title}
            </h2>
          }
          description={t.settings.channels.description}
        >
          {error && (
            <p role="alert" className="text-bad text-sm">
              {t.channels.unavailable}
            </p>
          )}
          {loading ? (
            <div role="status" className="text-muted-foreground text-sm">
              {t.common.loading}
            </div>
          ) : !groups.size && !error ? (
            <div className="text-muted-foreground text-sm">
              {t.settings.channels.disabled}
            </div>
          ) : (
            <div className="flex w-full flex-col gap-4">
              {Array.from(groups, ([id, group]) => (
                <ChannelProviderItem
                  key={id}
                  id={id}
                  group={group}
                  unavailable={!!error}
                  onRemoved={() => heading.current?.focus()}
                />
              ))}
            </div>
          )}
        </SettingsSection>
      )}
    </div>
  );
}
