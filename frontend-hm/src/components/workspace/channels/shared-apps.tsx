import { useQueryClient } from "@tanstack/react-query";
import {
  useLayoutEffect,
  useRef,
  useContext,
  useState,
  type ReactNode,
} from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import {
  loadTickets,
  storeTickets,
  type Ticket,
} from "@/core/channels/code-store";
import { reconcileChannels } from "@/core/channels/hooks";
import type { ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useTelegramBots } from "@/core/telegram-bots/hooks";
import { telegramPaused } from "@/core/telegram-bots/rows";

import { ServiceTile } from "../connections/parts";
import type { useSettingsChannels } from "../settings/use-settings-channels";

import { PictureContext } from "./channel-provider-icon";
import { CompanyApp } from "./company-app";
import { useAppText } from "./copy";
import { AppRow, LoadFailed, PANEL } from "./parts";
import { PersonalApp } from "./personal-app";
type Props = ReturnType<typeof useSettingsChannels> & {
  app?: string;
  telegram: ReactNode;
  telegramSummary?: string;
  focusTitle?: () => void;
};
const isOn = (p: ChannelProvider) =>
  !p.withdrawn && p.configured && p.switched_on !== false;
export function SharedApps(props: Props) {
  const { user } = useAuth();
  if (!user) return null;
  return (
    <Apps
      key={user.id}
      {...props}
      owner={user.id}
      admin={user.system_role === "admin"}
    />
  );
}
function Apps({
  owner,
  admin,
  app,
  groups,
  loading,
  error,
  telegramKnown,
  telegramEnabled,
  pendingList,
  telegram,
  telegramSummary,
  focusTitle,
}: Props & { owner: string; admin: boolean }) {
  const {
    say,
    count,
    companyStatus,
    waiting,
    product,
    stopped,
    gone,
    switchedOff,
    common,
    company,
  } = useAppText();
  const client = useQueryClient();
  const [tickets, setTickets] = useState(() => loadTickets(owner));
  const [first, id] = app?.split("/") ?? [];
  const business = admin && first === "company";
  const key = (business ? id : first) ?? "";
  const group = groups.get(key);
  const provider = group?.provider;
  const pictures = useContext(PictureContext);
  const entries = [...groups.values()].flatMap((g) =>
    g.provider && g.provider.provider !== "telegram" ? [g.provider] : [],
  );
  const offered = entries.filter((p) => !p.withdrawn);
  const configured = offered.filter(isOn);
  const paused = telegramPaused(useTelegram());
  const { data: bots } = useTelegramBots();
  const telegramCount = Number(
    telegramEnabled || !!groups.get("telegram")?.provider?.enabled,
  );
  const on = configured.length + (paused ? 0 : telegramCount);
  const total = offered.length + telegramCount;
  const attention = configured.filter((p) => !p.running).length;
  const summary = pendingList
    ? undefined
    : !on
      ? say("None switched on", "尚未开启任何应用")
      : !attention
        ? say(
            `${on} of ${total} switched on`,
            `已开启 ${on} 项，共 ${total} 项`,
          )
        : attention === 1
          ? say(
              `${on} of ${total} switched on, 1 needs attention`,
              `已开启 ${on} 项，共 ${total} 项，1 项需要处理`,
            )
          : say(
              `${on} of ${total} switched on, ${attention} need attention`,
              `已开启 ${on} 项，共 ${total} 项，${attention} 项需要处理`,
            );
  const alive = useRef(false);
  const latest = useRef(tickets);
  useLayoutEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  function change(ticket?: Ticket) {
    if (!alive.current) return;
    const next = { ...latest.current };
    if (ticket) next[key] = ticket;
    else delete next[key];
    latest.current = next;
    storeTickets(owner, next);
    setTickets(next);
  }
  if (first === "telegram" && telegramKnown) return telegram;
  // What a person cannot connect stands here only for what they have in it.
  const listed = [
    ...(telegramKnown && !groups.has("telegram") ? ["telegram"] : []),
    ...groups.keys(),
  ].filter((id) => {
    const { provider: p, connections } = groups.get(id) ?? { connections: [] };
    if (connections.length) return true;
    if (id === "telegram" && telegramKnown)
      return (
        !paused || (!!bots && bots.bots.length + bots.removed_bots.length > 0)
      );
    return !!p && isOn(p);
  });
  const anyOff =
    (telegramKnown && paused) ||
    entries.some(
      (p) => p.configured && !p.withdrawn && p.switched_on === false,
    );
  const stateOf = (p: ChannelProvider, n: number) =>
    pendingList
      ? count(n)
      : p.withdrawn
        ? gone
        : p.configured && p.switched_on === false
          ? switchedOff
          : !p.running
            ? stopped
            : (tickets[p.provider]?.until ?? 0) > Date.now()
              ? waiting
              : count(n);
  return (
    <div className="flex min-h-full flex-col gap-3 md:min-h-[calc(100%_-_60px)]">
      {error && (
        <LoadFailed
          again={() => {
            focusTitle?.();
            void reconcileChannels(client);
          }}
        />
      )}
      {loading && !groups.size ? (
        <p role="status">{common.loading}</p>
      ) : group && provider && key !== "telegram" ? (
        <>
          {business && (
            <div className="flex items-center gap-3">
              <ServiceTile
                name={provider.display_name}
                picture={provider.picture_url}
              />
              <strong>{provider.display_name}</strong>
            </div>
          )}
          {business ? (
            <CompanyApp
              clearTicket={() => change()}
              pendingList={pendingList}
              key={key}
              p={provider}
              focusTitle={focusTitle}
            />
          ) : (
            <PersonalApp
              key={key}
              p={pendingList ? { ...provider, running: false } : provider}
              pendingList={pendingList}
              rows={group.connections}
              connecting={id === "connect"}
              ticket={tickets[key]}
              update={change}
              focusTitle={focusTitle}
            />
          )}
        </>
      ) : pendingList && business ? null : business ? (
        <>
          <p>
            {say(
              "Set an app up once. Each person then connects their own account.",
              "每个应用只需设置一次，然后每个人连接自己的账号。",
            )}
          </p>
          <div className={PANEL}>
            {entries.map((p) => (
              <AppRow
                key={p.provider}
                path={"company/" + p.provider}
                provider={p}
                name={p.display_name}
                summary={companyStatus(p)}
                mark={
                  p.unverified ? say("Not tested yet", "尚未测试") : undefined
                }
              />
            ))}
          </div>
        </>
      ) : (
        <>
          <p>
            {entries.some((p) => p.requires_connection === false)
              ? say(
                  `Write to ${product} from an app you already use.`,
                  `在常用应用中向 ${product} 发送消息。`,
                )
              : say(
                  `Write to ${product} from an app you already use. It answers only the accounts you connect.`,
                  `在常用应用中向 ${product} 发送消息。它只回复你连接的账号。`,
                )}
          </p>
          {listed.length ? (
            <div className={PANEL}>
              {listed.map((id) => {
                const p = groups.get(id)?.provider;
                if (id === "telegram" && telegramKnown)
                  return (
                    <AppRow
                      key={id}
                      path={id}
                      provider={{
                        picture_url: p?.picture_url ?? pictures?.telegram,
                      }}
                      name="Telegram"
                      summary={telegramSummary}
                    />
                  );
                return (
                  p && (
                    <AppRow
                      key={id}
                      path={id}
                      provider={p}
                      name={p.display_name}
                      summary={stateOf(p, groups.get(id)!.connections.length)}
                    />
                  )
                );
              })}
            </div>
          ) : (
            anyOff &&
            !pendingList && (
              <p>
                {admin
                  ? say(
                      "Every chat app is switched off. Switch one on under “Apps for the company”.",
                      "所有聊天应用都已关闭。请在“公司的应用”中开启。",
                    )
                  : say(
                      "No chat app is available here at the moment. Ask an administrator.",
                      "目前没有可用的聊天应用。请咨询管理员。",
                    )}
              </p>
            )
          )}
          {admin && (
            <>
              <h3 className="font-semibold">
                {say("For administrators", "管理员专用")}
              </h3>
              <div className={PANEL}>
                <AppRow path="company" name={company} summary={summary} />
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
