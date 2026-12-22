"use client";

import { useAIModelsEntryValue } from "@/core/ai-models/hooks";
import { useAppearance } from "@/core/appearance/context";
import { useAuth } from "@/core/auth/AuthProvider";
import { useConnections } from "@/core/connections/hooks";
import { useSeats, useTelegram } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useMemory } from "@/core/memory/hooks";
import { type useNotification } from "@/core/notification/hooks";
import { useTestNotificationFailure } from "@/core/notification/test-notification";
import { useLocalSettings } from "@/core/settings";
import { useTelegramBots } from "@/core/telegram-bots/hooks";
import { telegramPaused } from "@/core/telegram-bots/rows";

import type { SettingsSectionId } from "./settings-sections";

export function useSettingsRowValues(
  { permission, isSupported }: ReturnType<typeof useNotification>,
  botsToCheck: number,
  /** Takes the place of the number on the row Connections. */
  connectionsToCheck?: string,
): Partial<Record<SettingsSectionId, string>> {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const { choice, current, darkOnly, enabled: themesEnabled } = useAppearance();
  const [preferences] = useLocalSettings();
  const notificationFailed = useTestNotificationFailure();
  const telegram = useTelegram();
  const bots = useTelegramBots();
  const { memory, error: memoryError } = useMemory();
  const connections = useConnections();
  const seats = useSeats();
  const aiModels = useAIModelsEntryValue();
  const copy = t.settings.navigation;
  const language = locale === "zh-CN" ? "中文" : "English";
  const appearance = darkOnly
    ? t.settings.appearance.dark
    : choice === "system"
      ? copy.system
      : t.settings.appearance[choice === "dark" ? "dark" : "light"];
  const notification =
    !isSupported || notificationFailed
      ? copy.notificationsUnavailable
      : permission === "denied"
        ? copy.notificationsBlocked
        : preferences.notification.enabled && permission === "granted"
          ? copy.on
          : copy.off;

  let telegramValue: string | undefined;
  if (!bots.isError && bots.data) {
    const count = bots.data.bots.filter(
      (bot) => bot.state === "connected",
    ).length;
    if (telegramPaused(telegram))
      telegramValue = locale === "zh-CN" ? "已关闭" : "Switched off";
    else if (botsToCheck)
      telegramValue = t.telegramBots.sidebar.attention({ count: botsToCheck });
    else if (count) telegramValue = copy.bots(count);
    else if (bots.data.bots.some((bot) => bot.state === "waiting_connect"))
      telegramValue = copy.telegramWaiting;
    else if (bots.data.bots.length || bots.data.removed_bots.length)
      telegramValue = copy.telegramDisconnected;
    else
      telegramValue =
        telegram.enabled && telegram.bots === "ready"
          ? copy.telegramNotConnected
          : copy.telegramUnavailable;
  }

  let connectionsValue: string | undefined;
  if (!connections.isError && connections.data) {
    const { services } = connections.data;
    const accounts = services.flatMap(({ personal, company }) => [
      personal,
      company,
    ]);
    const needs = accounts.filter(
      (account) => account?.state === "needs-reconnect",
    ).length;
    const connected = accounts.filter(
      (account) => account?.state === "connected",
    ).length;
    connectionsValue = needs
      ? copy.reconnect(needs)
      : connected
        ? copy.connected(connected)
        : services.some(
              (service) =>
                service.status === "on" || service.status === "being-set-up",
            )
          ? copy.noneConnected
          : copy.noConnectionsEnabled;
  }

  const facts = memory?.facts?.length ?? 0;
  return {
    account: user?.name?.trim() ? user.name : user?.email,
    appearance: `${themesEnabled && current ? `${current.name[locale === "zh-CN" ? "zh" : "en"]}, ${appearance.toLocaleLowerCase(locale)}` : appearance} · ${language}`,
    notification,
    channels: telegramValue,
    memory:
      memoryError || !memory
        ? undefined
        : facts
          ? copy.facts(facts)
          : copy.noFacts,
    connections: connectionsToCheck ?? connectionsValue,
    about:
      user?.system_role === "admin" ? copy.versionAndSupport : copy.version,
    customAgents: copy.advanced,
    people: seats ? copy.seats(seats.inUse, seats.allowed) : undefined,
    aiModels,
  };
}
