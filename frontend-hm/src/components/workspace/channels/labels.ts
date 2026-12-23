import { isOn } from "@/core/channels/provider-state";
import type { ChannelProvider } from "@/core/channels/types";

import type { Group } from "../settings/use-settings-channels";
export function accountCount(n: number, zh: boolean) {
  return zh
    ? n
      ? `已连接 ${n} 个账号`
      : "未连接"
    : n
      ? `${n} account${n === 1 ? "" : "s"} connected`
      : "Not connected";
}
/**
 * What works for this person: app names as the Channels page sorts them. If
 * nothing works, the accounts kept in apps that do not work, or else a bot that
 * waits for Start. It denies nothing while the bots are unread.
 */
export function accountSummary(
  groups: Map<string, Group>,
  locale: string,
  isStarting: (id: string) => boolean,
  telegram: {
    /** The installation's bots have their own state, apart from any app. */
    managed: boolean;
    ready: boolean;
    connected: number;
    /** The words for a bot that waits, where one does. */
    waiting?: string;
    unread: boolean;
  },
) {
  const bots = telegram.ready ? telegram.connected : 0;
  // As on the list: Telegram comes first where the answer does not place it.
  const names = bots && !groups.has("telegram") ? ["Telegram"] : [];
  let kept = telegram.ready ? 0 : telegram.connected;
  for (const [id, { provider: p, connections }] of groups) {
    const managed = id === "telegram" && telegram.managed;
    const works = managed
      ? telegram.ready
      : !!p && isOn(p) && (!!p.running || isStarting(id));
    if (!works) kept += connections.length;
    else if (connections.length || (managed && bots))
      names.push(id === "telegram" ? "Telegram" : (p?.display_name ?? id));
  }
  if (names.length) return names.join(locale === "zh-CN" ? "、" : ", ");
  if (telegram.unread) return undefined;
  const zh = locale === "zh-CN";
  if (!kept) return telegram.waiting ?? accountCount(0, zh);
  return zh
    ? `保留 ${kept} 个账号`
    : `${kept} account${kept === 1 ? "" : "s"} kept`;
}
/** The page of the provider's app, in place of the steps for a company's own. */
export function offersSimplerWay(p: ChannelProvider, own: boolean) {
  return !p.configured && !!p.shared_app && !(own && p.shared_app.own_offered);
}
/** The page of the provider's app in use, and not the steps for one's own. */
export function usesProviders(p: ChannelProvider, own: boolean) {
  return (
    p.configured &&
    p.shared_app?.in_use === "provider" &&
    !(own && p.shared_app.own_offered)
  );
}
/** It was taken out at the chat service; while it is offered, a button adds it. */
export function addsAgain(p: ChannelProvider, own: boolean) {
  return (
    usesProviders(p, own) &&
    !!p.shared_app?.removed &&
    p.shared_app.state !== "ended"
  );
}
export function channelHeading(
  path: string,
  groups: Map<string, Group>,
  zh: boolean,
  admin: boolean,
  product: string,
) {
  const [first, second] = path.split("/");
  if (first === "company") {
    if (!admin) return;
    const [, , page] = path.split("/");
    const app = page && groups.get(second ?? "")?.provider;
    if (app) {
      const name = app.display_name;
      if (page === "ready") return name;
      const own = page === "own";
      if (
        offersSimplerWay(app, own) ||
        (addsAgain(app, own) && app.shared_app?.state === "open")
      )
        return zh
          ? `将 ${product} 添加到 ${name}`
          : `Add ${product} to ${name}`;
      if (usesProviders(app, own)) return name;
      if (app.configured && app.shared_app?.in_use !== "provider")
        return zh ? `更改 ${name} 的密钥` : `Change the ${name} keys`;
      return zh ? `设置 ${name}` : `Set up ${name}`;
    }
    return second === "telegram"
      ? zh
        ? "公司的 Telegram"
        : "Telegram for the company"
      : zh
        ? "公司的应用"
        : "Apps for the company";
  }
  if (first === "telegram") return "Telegram";
  const name = groups.get(first ?? "")?.provider?.display_name;
  if (name && second === "connect")
    return zh ? `连接 ${name}` : `Connect ${name}`;
  return name;
}
