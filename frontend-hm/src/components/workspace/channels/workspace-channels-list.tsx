"use client";

import { CheckIcon, LoaderCircleIcon } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  SidebarGroup,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { Skeleton } from "@/components/ui/skeleton";
import { TelegramSidebarRow } from "@/components/workspace/telegram/sidebar-row";
import { useChannelProviders } from "@/core/channels/hooks";
import {
  providerCanConnect,
  providerCanEditRuntimeConfig,
  providerNeedsRuntimeConfig,
} from "@/core/channels/provider-state";
import type { ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { openChatApp } from "../settings/settings-dialog-store";

import { ChannelProviderIcon } from "./channel-provider-icon";
import { useChannelConnectFlow } from "./use-channel-connect-flow";

function getProviderUnavailableReason(
  provider: ChannelProvider,
  t: ReturnType<typeof useI18n>["t"],
): string | undefined {
  if (provider.unavailable_reason) {
    return provider.unavailable_reason;
  }
  if (!provider.enabled) {
    return t.channels.disabled;
  }
  if (!provider.configured) {
    return t.channels.unconfigured;
  }
  return provider.unavailable_reason ?? undefined;
}

export function WorkspaceChannelsList() {
  const { open, openMobile, isMobile } = useSidebar();
  const isSidebarOpen = isMobile ? openMobile : open;
  const { t } = useI18n();
  const { enabled, providers, isLoading, error } = useChannelProviders();
  const flow = useChannelConnectFlow();
  const visibleProviders = providers.filter((provider) => provider.enabled);
  const telegram = useTelegram();
  const telegramShown =
    telegram.known && telegram.enabled && telegram.bots === "ready";

  const shared =
    enabled && !error
      ? providers.filter(
          (p) =>
            p.provider !== "telegram" &&
            typeof p.running === "boolean" &&
            (p.personal_binding_enabled !== false || p.withdrawn),
        )
      : [];
  if (isSidebarOpen && shared.length) {
    const rows = providers.filter((p) =>
      p.provider === "telegram"
        ? telegramShown
        : shared.includes(p) &&
          ((!p.withdrawn && p.configured) ||
            p.connection_status === "connected" ||
            (p.withdrawn && p.connected_count === undefined)),
    );
    if (!telegramShown && !rows.length) return null;
    return (
      <SidebarGroup className="pt-0">
        <SidebarGroupLabel>{t.sidebar.channels}</SidebarGroupLabel>
        <SidebarMenu>
          {telegramShown &&
            !providers.some((p) => p.provider === "telegram") && (
              <TelegramSidebarRow nested />
            )}
          {rows.map((p) =>
            p.provider === "telegram" ? (
              <TelegramSidebarRow nested key="telegram" />
            ) : (
              <SidebarMenuItem key={p.provider}>
                <button
                  type="button"
                  className="control-target hover:bg-sidebar-accent flex w-full items-center gap-2 rounded-md px-2 text-sm"
                  onClick={() => openChatApp(p.provider)}
                >
                  <ChannelProviderIcon provider={p.provider} />
                  {p.display_name}
                </button>
              </SidebarMenuItem>
            ),
          )}
        </SidebarMenu>
      </SidebarGroup>
    );
  }
  if (!isSidebarOpen || !telegramShown) {
    return null;
  }

  if (isLoading) {
    return (
      <SidebarGroup className="pt-0">
        <SidebarGroupLabel>{t.sidebar.channels}</SidebarGroupLabel>
        <div className="space-y-2 px-2 py-1">
          <Skeleton className="h-8 w-full" />
          <Skeleton className="h-8 w-full" />
          <Skeleton className="h-8 w-full" />
        </div>
      </SidebarGroup>
    );
  }

  const shownProviders = error || !enabled ? [] : visibleProviders;
  return (
    <SidebarGroup className="pt-0">
      <SidebarGroupLabel>{t.sidebar.channels}</SidebarGroupLabel>
      <SidebarMenu>
        <TelegramSidebarRow />
        {shownProviders.map((provider) => {
          const canEditRuntimeConfig =
            flow.isAdmin && providerCanEditRuntimeConfig(provider);
          const isConnected =
            !provider.unavailable_reason &&
            provider.connection_status === "connected";
          const isPending = flow.isPending(provider.provider);
          const canConnect = providerCanConnect(provider);
          const unavailableReason = getProviderUnavailableReason(provider, t);

          return (
            <SidebarMenuItem key={provider.provider}>
              <div className="hover:bg-sidebar-accent flex min-h-11 items-center gap-2 rounded-md px-2 transition-colors">
                <ChannelProviderIcon
                  provider={provider.provider}
                  className="size-5 shrink-0"
                />
                <span className="min-w-0 flex-1 truncate text-sm font-medium">
                  {provider.display_name}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant={isConnected ? "outline" : "secondary"}
                  className={cn(
                    "h-8 w-24 px-2 text-xs",
                    isConnected && "gap-1",
                  )}
                  disabled={flow.busy || (!canConnect && !canEditRuntimeConfig)}
                  title={unavailableReason}
                  onClick={(event) => {
                    if (
                      (flow.isAdmin && providerNeedsRuntimeConfig(provider)) ||
                      (isConnected && canEditRuntimeConfig)
                    ) {
                      flow.openSetup(provider, event.currentTarget);
                      return;
                    }

                    if (!canConnect) {
                      toast.error(unavailableReason ?? t.channels.unavailable);
                      return;
                    }

                    void flow.startConnect(provider, event.currentTarget);
                  }}
                >
                  {isPending ? (
                    <LoaderCircleIcon className="size-3.5 animate-spin" />
                  ) : isConnected ? (
                    <CheckIcon className="size-3.5" />
                  ) : null}
                  <span>
                    {isConnected ? t.channels.connected : t.channels.connect}
                  </span>
                </Button>
              </div>
            </SidebarMenuItem>
          );
        })}
      </SidebarMenu>
      {flow.dialogs}
    </SidebarGroup>
  );
}
