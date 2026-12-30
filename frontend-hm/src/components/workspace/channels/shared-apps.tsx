import { useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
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
import {
  reconcileChannels,
  useFollowDirectory,
  useStartingApps,
} from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import type { ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useTelegramBots } from "@/core/telegram-bots/hooks";
import { telegramPaused } from "@/core/telegram-bots/rows";
import { cn } from "@/lib/utils";

import { openChatApp, replaceChatApp } from "../settings/settings-dialog-store";
import type { useSettingsChannels } from "../settings/use-settings-channels";

import { SlackSetup } from "./add-slack";
import { AppReady } from "./app-ready";
import { AppSetup } from "./app-setup";
import { PictureContext } from "./channel-provider-icon";
import { CompanyLink } from "./company-link";
import { CompanyList, type Removed } from "./company-list";
import { useAppText } from "./copy";
import { AppRow, LoadFailed, PANEL } from "./parts";
import { PersonalApp } from "./personal-app";
import { TelegramDetails } from "./telegram-details";
type Props = ReturnType<typeof useSettingsChannels> & {
  app?: string;
  telegram: ReactNode;
  telegramSummary?: string;
  telegramWarns?: boolean;
  focusTitle?: () => void;
};
/** A page of an app that has nothing to show gives way to the list. */
function ToList() {
  useEffect(() => replaceChatApp("company"), []);
  return null;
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
  pendingList,
  notSetUp,
  telegram,
  telegramSummary,
  telegramWarns,
  focusTitle,
}: Props & { owner: string; admin: boolean }) {
  const { say, count, waiting, product, stopped, gone, switchedOff, common } =
    useAppText();
  const client = useQueryClient();
  const [tickets, setTickets] = useState(() => loadTickets(owner));
  const [first = "", second, third] = app?.split("/") ?? [];
  const [removed, setRemoved] = useState<Removed>();
  // What the list says of an app ends where a page of an app is opened.
  const opened = !!third;
  useEffect(() => {
    if (opened) setRemoved(undefined);
  }, [opened]);
  const company = admin && first === "company";
  const group = groups.get(first);
  const provider = group?.provider;
  const pictures = useContext(PictureContext);
  const paused = telegramPaused(useTelegram());
  const { data: bots } = useTelegramBots();
  const alive = useRef(false);
  const latest = useRef(tickets);
  useLayoutEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  function change(id: string, ticket?: Ticket) {
    if (!alive.current) return;
    const next = { ...latest.current };
    if (ticket) next[id] = ticket;
    else delete next[id];
    latest.current = next;
    storeTickets(owner, next);
    setTickets(next);
  }
  const { isStarting } = useStartingApps();
  // The app whose account the person asked to connect from another page.
  const asked = useRef<string>(undefined);
  useEffect(() => {
    if (app !== `${asked.current}/connect`) asked.current = undefined;
  }, [app]);
  const take = () => {
    if (asked.current !== first) return false;
    asked.current = undefined;
    return true;
  };
  const companyPage = () => {
    const setup = third === "setup" || third === "own";
    if (!setup && third !== "ready") return null;
    const target = groups.get(second ?? "");
    const p = target?.provider;
    const shown =
      p && second !== "telegram" && p.connected_count !== undefined
        ? setup
          ? !p.withdrawn
          : isOn(p)
        : false;
    if (!shown)
      return error ? (
        <LoadFailed
          again={() => {
            focusTitle?.();
            void reconcileChannels(client);
          }}
        />
      ) : loading ? (
        <p role="status">{common.loading}</p>
      ) : (
        <ToList />
      );
    const pages = {
      p: p!,
      focusTitle,
      forget: () => change(p!.provider),
      removed: (how?: Removed["how"]) =>
        setRemoved({
          id: p!.provider,
          name: p!.display_name,
          how,
          accounts: !!p!.connected_count,
        }),
    };
    return setup ? (
      second === "slack" ? (
        <SlackSetup {...pages} own={third === "own"} />
      ) : (
        <AppSetup key={p!.provider} {...pages} />
      )
    ) : (
      <AppReady
        p={p!}
        connected={target!.connections.some((x) => x.status === "connected")}
        starting={isStarting(p!.provider)}
        connect={() => {
          asked.current = p!.provider;
          openChatApp(p!.provider + "/connect");
        }}
      />
    );
  };
  // The company's list and an app's own page follow it themselves.
  const overview =
    !company && (first === "telegram" ? !telegramKnown : !provider);
  useFollowDirectory(
    overview &&
      [...groups.values()].some(
        ({ provider: p }) =>
          p &&
          !(p.provider === "telegram" && telegramKnown) &&
          isOn(p) &&
          !p.running,
      ),
  );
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
    [...groups.values()].some(
      ({ provider: p }) =>
        p?.configured && !p.withdrawn && p.switched_on === false,
    );
  const unset =
    notSetUp ||
    [...groups.values()].some(
      ({ provider: p }) => p && !p.configured && !p.withdrawn,
    );
  const stateOf = (p: ChannelProvider, n: number) =>
    pendingList
      ? count(n)
      : p.withdrawn
        ? gone
        : p.configured && p.switched_on === false
          ? switchedOff
          : !p.running && !isStarting(p.provider)
            ? stopped
            : (tickets[p.provider]?.until ?? 0) > Date.now()
              ? waiting
              : count(n);
  return (
    <div
      className={cn(
        "flex min-h-full flex-col gap-3 md:min-h-[calc(100%_-_60px)]",
        company && "[&_button]:scroll-my-2",
      )}
    >
      {!!error && !company && (
        <LoadFailed
          again={() => {
            focusTitle?.();
            void reconcileChannels(client);
          }}
        />
      )}
      {company ? (
        (companyPage() ??
        (second === "telegram" && telegramKnown ? (
          <TelegramDetails focusTitle={focusTitle} />
        ) : (
          <CompanyList
            groups={groups}
            telegramKnown={telegramKnown}
            loading={loading}
            error={error}
            focusTitle={focusTitle}
            forget={change}
            removed={removed}
            setRemoved={setRemoved}
          />
        )))
      ) : loading && !groups.size ? (
        <p role="status">{common.loading}</p>
      ) : group && provider && first !== "telegram" ? (
        <PersonalApp
          key={first}
          p={pendingList ? { ...provider, running: false } : provider}
          pendingList={pendingList}
          rows={group.connections}
          connecting={second === "connect"}
          ticket={tickets[first]}
          update={(ticket) => change(first, ticket)}
          focusTitle={focusTitle}
          take={take}
        />
      ) : (
        <>
          <p className="text-muted-foreground">
            {[...groups.values()].some(
              ({ provider: p }) =>
                p?.provider !== "telegram" && p?.requires_connection === false,
            )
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
                      warn={telegramWarns}
                    />
                  );
                if (!p) return null;
                const state = stateOf(p, groups.get(id)!.connections.length);
                return (
                  <AppRow
                    key={id}
                    path={id}
                    provider={p}
                    name={p.display_name}
                    summary={state}
                    warn={state === stopped}
                  />
                );
              })}
            </div>
          ) : (
            (anyOff || unset) &&
            !pendingList &&
            !loading &&
            !error && (
              <p>
                {anyOff
                  ? admin
                    ? say(
                        "Every chat app is switched off. Switch one on under “Apps for the company”.",
                        "所有聊天应用都已关闭。请在“公司的应用”中开启。",
                      )
                    : say(
                        "No chat app is available here at the moment. Ask an administrator.",
                        "目前没有可用的聊天应用。请咨询管理员。",
                      )
                  : admin
                    ? say(
                        "No chat app is set up yet. Set one up under “Apps for the company”. Then you and everyone else can connect an account here.",
                        "尚未设置聊天应用。请在“公司的应用”中设置。之后你和其他人就可以在这里连接账号。",
                      )
                    : say(
                        "No chat app is set up here yet. Ask an administrator.",
                        "这里尚未设置聊天应用。请咨询管理员。",
                      )}
              </p>
            )
          )}
          {admin && (
            <CompanyLink
              groups={groups}
              telegramKnown={telegramKnown}
              pendingList={pendingList}
            />
          )}
        </>
      )}
    </div>
  );
}
