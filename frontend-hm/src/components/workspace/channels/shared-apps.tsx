import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import {
  useLayoutEffect,
  useRef,
  useContext,
  useState,
  type ReactNode,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  loadTickets,
  storeTickets,
  type Ticket,
} from "@/core/channels/code-store";
import { reconcileChannels } from "@/core/channels/hooks";
import type { ChannelProvider } from "@/core/channels/types";

import { ServiceTile } from "../connections/parts";
import { openChatApp } from "../settings/settings-dialog-store";
import type { useSettingsChannels } from "../settings/use-settings-channels";

import { PictureContext } from "./channel-provider-icon";
import { CompanyApp } from "./company-app";
import { useAppText } from "./copy";
import { PersonalApp } from "./personal-app";
type Props = ReturnType<typeof useSettingsChannels> & {
  app?: string;
  telegram: ReactNode;
  telegramSummary?: string;
  focusTitle?: () => void;
};
function Row({
  name,
  summary,
  path,
  provider,
  mark,
}: {
  name: string;
  summary?: string;
  path: string;
  provider?: Pick<ChannelProvider, "picture_url">;
  mark?: string;
}) {
  return (
    <button
      type="button"
      data-theme-part="row"
      className="control-target hover:bg-muted flex w-full items-center gap-3 p-3 text-left"
      onClick={() => openChatApp(path)}
    >
      {provider && <ServiceTile name={name} picture={provider.picture_url} />}
      <span className="min-w-0 flex-1">
        <span className="block font-semibold">{name}</span>
        <span className="text-muted-foreground block text-sm">{summary}</span>
        {mark && <Badge variant="outline">{mark}</Badge>}
      </span>
      <ChevronRight className="size-4 shrink-0" aria-hidden="true" />
    </button>
  );
}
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
    common,
    company,
    failed,
    retry,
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
  const configured = offered.filter((p) => p.configured);
  const telegramCount = Number(
    telegramEnabled || !!groups.get("telegram")?.provider?.enabled,
  );
  const on = configured.length + telegramCount;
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
  const panel =
    "bg-card divide-border divide-y overflow-hidden rounded-xl border";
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
  return (
    <div className="flex min-h-full flex-col gap-3 md:min-h-[calc(100%_-_60px)]">
      {error && (
        <div role="alert">
          {failed}{" "}
          <Button
            variant="outline"
            onClick={() => {
              focusTitle?.();
              void reconcileChannels(client);
            }}
          >
            {retry}
          </Button>
        </div>
      )}
      {loading && !groups.size ? (
        <p role="status">{common.loading}</p>
      ) : group && provider && key !== "telegram" ? (
        <>
          <div className="flex items-center gap-3">
            <ServiceTile
              name={provider.display_name}
              picture={provider.picture_url}
            />
            <strong>{provider.display_name}</strong>
          </div>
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
          <div className={panel}>
            {entries.map((p) => (
              <Row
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
          <div className={panel}>
            {[
              ...(telegramKnown && !groups.has("telegram") ? ["telegram"] : []),
              ...groups.keys(),
            ].map((appId) => {
              const p = groups.get(appId)?.provider;
              if (appId === "telegram" && telegramKnown)
                return (
                  <Row
                    key={appId}
                    path="telegram"
                    provider={{
                      picture_url: p?.picture_url ?? pictures?.telegram,
                    }}
                    name="Telegram"
                    summary={telegramSummary}
                  />
                );
              if (!p) return null;
              const n = groups.get(p.provider)?.connections.length ?? 0;
              if (!n && (!p.configured || p.withdrawn)) return null;
              return (
                <Row
                  key={p.provider}
                  name={p.display_name}
                  provider={p}
                  path={p.provider}
                  summary={
                    pendingList
                      ? count(n)
                      : p.withdrawn
                        ? gone
                        : !p.running
                          ? stopped
                          : (tickets[p.provider]?.until ?? 0) > Date.now()
                            ? waiting
                            : count(n)
                  }
                />
              );
            })}
          </div>
          {admin && (
            <>
              <h3 className="font-semibold">
                {say("For administrators", "管理员专用")}
              </h3>
              <div className={panel}>
                <Row path="company" name={company} summary={summary} />
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
