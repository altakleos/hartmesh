"use client";

import { useLayoutEffect, useRef, useState } from "react";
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
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useDisconnectChannelConnection,
  useDisconnectChannelProvider,
} from "@/core/channels/hooks";
import {
  providerCanConnect,
  providerCanEditRuntimeConfig,
  providerNeedsRuntimeConfig,
} from "@/core/channels/provider-state";
import type { ChannelConnection } from "@/core/channels/types";
import { useI18n } from "@/core/i18n/hooks";
import {
  type ChannelsTranslations,
  useChannelsCopy,
} from "@/core/i18n/locales/channels";

import { ChannelProviderIcon } from "../channels/channel-provider-icon";
import { CompanyLink } from "../channels/company-link";
import { SharedApps } from "../channels/shared-apps";
import { useChannelConnectFlow } from "../channels/use-channel-connect-flow";

import { SettingsSection } from "./settings-section";
import type { Group, useSettingsChannels } from "./use-settings-channels";

function accountLabels(
  connections: ChannelConnection[],
  copy: ChannelsTranslations,
) {
  const names = new Map<string, number>();
  const identities = new Map<string, number>();
  const rows = connections.map((account) => {
    const name =
      [
        account.external_account_name ?? account.external_account_id,
        account.workspace_name ?? account.workspace_id,
      ]
        .filter(Boolean)
        .join(" · ") || account.id;
    const identity = [
      account.workspace_id && copy.workspaceId(account.workspace_id),
      account.external_account_id &&
        copy.accountId(account.external_account_id),
    ]
      .filter(Boolean)
      .join(" · ");
    const key = JSON.stringify([name, identity]);
    names.set(name, (names.get(name) ?? 0) + 1);
    identities.set(key, (identities.get(key) ?? 0) + 1);
    return { account, name, identity, key };
  });
  return rows.map(({ account, name, identity, key }) => {
    if (names.get(name) === 1) return { account, label: name };
    const detail =
      identity && identities.get(key) === 1
        ? identity
        : copy.connectionId(account.id);
    return { account, label: `${name} · ${detail}` };
  });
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
  const channelCopy = useChannelsCopy();
  const title = useRef<HTMLHeadingElement>(null);
  const flow = useChannelConnectFlow(() => {
    if (title.current?.getClientRects().length) title.current.focus();
    else onRemoved();
  });
  const unlink = useDisconnectChannelConnection();
  const disable = useDisconnectChannelProvider(id);
  const [confirm, setConfirm] = useState<"ready" | "pending" | "failed" | null>(
    null,
  );
  const disabling = confirm === "pending";
  const opener = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const feedback = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    feedback.current?.focus();
  }, [confirm]);
  const { provider, connections } = group;
  const name = provider?.display_name ?? id;
  const pending =
    flow.isPending(id) || unlink.isPending || disabling || disable.isPending;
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
  const configured = !unavailable && !!provider?.configured && flow.isAdmin;
  const local = provider?.personal_binding_enabled === false;
  const status =
    unavailable || !provider || provider.unavailable_reason
      ? channelCopy.unavailableShort
      : !provider.configured
        ? channelCopy.unconfigured
        : connections.length ||
            (local && provider.connection_status === "connected")
          ? channelCopy.connected
          : channelCopy.notConnected;
  return (
    <section
      data-theme-part="card"
      aria-label={name}
      className={
        group.hidden
          ? "hidden"
          : "grid min-w-0 gap-3 rounded-lg border p-4 [overflow-wrap:anywhere]"
      }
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
          {channelCopy.descriptions[id] ?? name}
        </p>
      )}
      {provider && !provider.configured && !flow.isAdmin && (
        <p className="text-sm">{channelCopy.askAdmin}</p>
      )}
      {accountLabels(connections, channelCopy).map(({ account, label }) => {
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
              aria-label={channelCopy.unlink(label)}
              onClick={() => {
                unlink.mutate(account.id, {
                  onSuccess: () => {
                    onRemoved();
                    toast.success(channelCopy.revoked);
                  },
                  onError: () => toast.error(channelCopy.unconfirmed),
                });
              }}
            >
              {channelCopy.disconnect}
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
                ? channelCopy.restoreNotifications
                : connections.length
                  ? channelCopy.connectAnother
                  : provider.connection_status === "revoked"
                    ? channelCopy.reconnect
                    : channelCopy.connect}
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
              {channelCopy.modify}
            </Button>
          )}
          {configured && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="text-bad h-auto max-w-full whitespace-normal"
              disabled={pending}
              ref={opener}
              onClick={() => setConfirm("ready")}
            >
              {channelCopy.disable(name)}
            </Button>
          )}
        </div>
      )}
      {(configured || !!confirm) && (
        <Dialog
          open={!!confirm}
          onOpenChange={(open) => {
            if (!open && !disabling) setConfirm(null);
          }}
        >
          <DialogContent
            className="[overflow-wrap:anywhere]"
            returnFocus={opener}
            showCloseButton={!disabling}
            onEscapeKeyDown={(event) => {
              if (disabling) event.preventDefault();
            }}
            onInteractOutside={(event) => {
              if (disabling) event.preventDefault();
            }}
            onCloseAutoFocus={(event) => {
              if (disable.isSuccess || !opener.current) {
                event.preventDefault();
                onRemoved();
              }
            }}
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              cancel.current?.focus();
            }}
          >
            <DialogHeader>
              <DialogTitle>{channelCopy.disableTitle(name)}</DialogTitle>
              <DialogDescription>
                {channelCopy.disableImpact(name)}
              </DialogDescription>
            </DialogHeader>
            {disabling && (
              <p ref={feedback} tabIndex={-1} role="status" className="text-sm">
                {channelCopy.disabling(name)}
              </p>
            )}
            {confirm === "failed" && (
              <p
                ref={feedback}
                tabIndex={-1}
                role="alert"
                className="text-bad text-sm"
              >
                {channelCopy.unconfirmed}
              </p>
            )}
            <DialogFooter>
              <Button
                ref={cancel}
                type="button"
                variant="outline"
                disabled={disabling}
                onClick={() => setConfirm(null)}
              >
                {t.common.cancel}
              </Button>
              {(configured || disabling) && (
                <Button
                  type="button"
                  variant="destructive"
                  className="h-auto max-w-full whitespace-normal"
                  disabled={pending}
                  onClick={() => {
                    setConfirm("pending");
                    disable.mutate(undefined, {
                      onSuccess: () => {
                        setConfirm(null);
                        toast.success(channelCopy.disabled);
                      },
                      onError: () => setConfirm("failed"),
                    });
                  }}
                >
                  {channelCopy.disable(name)}
                </Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {flow.dialogs}
    </section>
  );
}

type PageProps = ReturnType<typeof useSettingsChannels> & {
  focusSection?: () => void;
  app?: string;
  focusTitle?: () => void;
  telegramSummary?: string;
  telegramWarns?: boolean;
};
export function ChannelsSettingsPage(props: PageProps) {
  const { user } = useAuth();
  const { shared, telegramOnly } = props;
  const administrator = user?.system_role === "admin";
  const company = administrator && props.app?.split("/")[0] === "company";
  if (telegramOnly ? company : shared)
    return (
      <SharedApps
        {...props}
        telegram={
          <LocalChannels
            {...props}
            telegramOnly
            groups={
              new Map([...props.groups].filter(([id]) => id === "telegram"))
            }
          />
        }
      />
    );
  return (
    <LocalChannels
      {...props}
      companyLink={administrator && telegramOnly && !props.pendingList}
    />
  );
}
function LocalChannels({
  companyLink,
  pendingList,
  telegramKnown,
  telegramEnabled,
  telegramOnly,
  groups,
  loading,
  error,
  retryProviders,
  focusSection,
}: ReturnType<typeof useSettingsChannels> & {
  companyLink?: boolean;
  focusSection?: () => void;
}) {
  const { t } = useI18n();
  const channelCopy = useChannelsCopy();

  const heading = useRef<HTMLHeadingElement>(null);
  const showAccounts = Array.from(groups.values()).some(
    (group) => !group.hidden,
  );
  // The managed Telegram section must stay mounted while the catalog loads.
  return (
    <div className="space-y-8">
      {telegramKnown && (
        <>
          {/* The numbers of the company have a page of their own, except where
              the configuration decides about the apps. */}
          <TelegramBotsSection companyPage={telegramOnly} />
          <TelegramSetupFromSettings />
        </>
      )}
      {/* Personal Telegram accounts have their own controls even when no
          other service is known. Keep them mounted as other groups arrive. */}
      {telegramOnly && !groups.size ? (
        telegramEnabled === false &&
        !loading &&
        !error && <p>{t.settings.channels.disabled}</p>
      ) : (
        <SettingsSection
          className={telegramOnly && !showAccounts ? "hidden" : undefined}
          title={
            telegramOnly ? null : (
              <h2 ref={heading} tabIndex={-1}>
                {t.settings.channels.title}
              </h2>
            )
          }
          description={
            telegramOnly ? undefined : t.settings.channels.description
          }
        >
          {!telegramOnly && error && (
            <p role="alert" className="text-bad text-sm">
              {channelCopy.unavailable}
            </p>
          )}
          {retryProviders && (
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                focusSection?.();
                void retryProviders();
              }}
            >
              {channelCopy.tryAgain}
            </Button>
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
                  onRemoved={() => {
                    if (heading.current) heading.current.focus();
                    else focusSection?.();
                  }}
                />
              ))}
            </div>
          )}
        </SettingsSection>
      )}
      {companyLink && (
        <section className="space-y-3">
          <CompanyLink
            groups={groups}
            telegramKnown={telegramKnown}
            pendingList={pendingList}
          />
        </section>
      )}
    </div>
  );
}
