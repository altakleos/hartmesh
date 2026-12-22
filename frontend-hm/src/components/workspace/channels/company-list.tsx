import { useQueryClient } from "@tanstack/react-query";
import { useContext } from "react";

import {
  FOLLOW_MS,
  reconcileChannels,
  useFollowDirectory,
} from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import { useFeatures, useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import type { AdminSummary } from "@/core/telegram-bots/api";
import {
  useSwitchTelegram,
  useTelegramReader,
  useTelegramSummary,
} from "@/core/telegram-bots/hooks";
import { sectionNoticeOf, telegramSwitchOf } from "@/core/telegram-bots/rows";
import { telegramText } from "@/core/telegram-bots/text";

import { openChatApp } from "../settings/settings-dialog-store";
import type { Group } from "../settings/use-settings-channels";

import { PictureContext } from "./channel-provider-icon";
import { CompanyApp } from "./company-app";
import { companyApps } from "./company-link";
import { CompanyRow } from "./company-row";
import { useAppText } from "./copy";
import { LoadFailed } from "./parts";

function TelegramRow({
  counts,
  picture,
}: {
  counts: AdminSummary;
  picture?: string | null;
}) {
  const { t } = useI18n();
  const { say } = useAppText();
  const feature = useTelegram();
  const reader = useTelegramReader();
  const change = useSwitchTelegram();
  const state = telegramSwitchOf(feature, counts);
  const notice =
    state === "on" ? sectionNoticeOf(feature, counts.bots > 0) : null;
  // A bot that starts, or a fault that ends, shows without another visit.
  useFeatures(() => null, { refetchInterval: notice ? FOLLOW_MS : false });
  const { provider } = reader;
  return (
    <CompanyRow
      id="telegram"
      name="Telegram"
      picture={picture}
      bot
      count={counts.bots}
      on={state === "on"}
      locked={
        state !== "provider"
          ? undefined
          : feature.reason === "off"
            ? say(
                `Switched off by ${provider}. Ask ${provider} to switch it on.`,
                `已由 ${provider} 关闭。请联系 ${provider} 开启。`,
              )
            : t.telegramBots.unavailable.unknown
      }
      warning={
        notice
          ? [
              telegramText(t.telegramBots, notice.key, reader),
              notice.next && t.telegramBots.unavailable.next({ provider }),
            ]
              .filter(Boolean)
              .join(" ")
          : undefined
      }
      open={() => openChatApp("company/telegram")}
      change={change}
    />
  );
}

export interface Removed {
  id: string;
  name: string;
}

/** Every chat app of the company, Telegram first, each with its switch. */
export function CompanyList({
  groups,
  telegramKnown,
  loading,
  error,
  focusTitle,
  forget,
  removed,
  setRemoved,
}: {
  groups: Map<string, Group>;
  telegramKnown: boolean;
  loading: boolean;
  error: unknown;
  focusTitle?: () => void;
  forget: (id: string) => void;
  /** An app whose keys were removed, told here wherever that happened. */
  removed?: Removed;
  setRemoved: (app: Removed) => void;
}) {
  const { say, common } = useAppText();
  const client = useQueryClient();
  const pictures = useContext(PictureContext);
  const counts = useTelegramSummary();
  const apps = companyApps(groups);
  useFollowDirectory(apps.some((p) => isOn(p) && !p.running));
  const failed = !!error || (telegramKnown && !counts.data && counts.isError);
  const { isLoading } = useTelegram();
  // The rows come together: one that came later would push the others down.
  const waiting =
    (loading && !apps.length && !error) ||
    isLoading ||
    (telegramKnown && counts.isLoading);
  const cleared =
    removed && !apps.some((p) => p.provider === removed.id && p.configured)
      ? removed.name
      : undefined;
  return (
    <>
      {failed && (
        <LoadFailed
          again={() => {
            focusTitle?.();
            if (error) void reconcileChannels(client);
            if (telegramKnown && counts.isError) void counts.refetch();
          }}
        />
      )}
      <p className="text-muted-foreground">
        {say(
          "People can connect an app only while it is switched on. Switching it off keeps every account and bot.",
          "只有开启的应用才能连接。关闭后，所有账号和机器人都会保留。",
        )}
      </p>
      <p role="status" className={waiting || cleared ? undefined : "sr-only"}>
        {waiting
          ? common.loading
          : cleared &&
            say(
              `The ${cleared} keys are removed, and every account is disconnected.`,
              `${cleared} 的密钥已移除，所有账号均已断开连接。`,
            )}
      </p>
      {!waiting && (
        <ul>
          {telegramKnown && counts.data && (
            <TelegramRow
              counts={counts.data}
              picture={
                groups.get("telegram")?.provider?.picture_url ??
                pictures?.telegram
              }
            />
          )}
          {apps.map((p) => (
            <CompanyApp
              key={p.provider}
              p={p}
              focusTitle={focusTitle}
              forget={() => forget(p.provider)}
              removed={() =>
                setRemoved({ id: p.provider, name: p.display_name })
              }
            />
          ))}
        </ul>
      )}
    </>
  );
}
