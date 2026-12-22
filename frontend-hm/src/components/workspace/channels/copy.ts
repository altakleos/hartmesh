import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";

import { accountCount } from "./labels";
export function useAppText() {
  const { locale, t } = useI18n(),
    product = useProductName(),
    zh = locale === "zh-CN";
  const say = (en: string, cn: string) => (zh ? cn : en);
  const time = (value: number) =>
    new Date(value).toLocaleTimeString(locale, {
      hour: "numeric",
      minute: "2-digit",
    });
  const count = (n: number) => accountCount(n, zh);
  const stopped = say("Not working at the moment", "暂时无法使用");
  const gone = say("No longer offered", "不再提供");
  const group = (id: string) => ["feishu", "wecom", "qq"].includes(id);
  function account(row: ChannelConnection, p: ChannelProvider) {
    const date = row.connected_at ? new Date(row.connected_at) : null;
    const day = date?.toLocaleDateString(locale, {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
    const name = row.external_account_name?.trim()
      ? row.external_account_name.trim()
      : undefined;
    const title = group(p.provider)
      ? (row.workspace_name ??
        name ??
        say(`Chat in ${p.display_name}`, `${p.display_name} 中的聊天`))
      : (name ?? say(`${p.display_name} account`, `${p.display_name} 账号`));
    const when =
      date && day
        ? name || group(p.provider)
          ? say(`since ${day}`, `自 ${day} 起`)
          : say(
              `Connected ${day} at ${time(+date)}`,
              `连接于 ${day} ${time(+date)}`,
            )
        : null;
    return {
      title,
      detail: [!group(p.provider) && row.workspace_name, when]
        .filter(Boolean)
        .join(" · "),
    };
  }
  function companyStatus(p: ChannelProvider) {
    const n = p.connected_count ?? 0;
    return p.withdrawn
      ? gone
      : !p.configured
        ? say("Not set up", "未设置")
        : !p.running
          ? say("Set up, but not running", "已设置，但未运行")
          : say(
              `On · ${n} account${n === 1 ? "" : "s"} connected`,
              `已开启 · 已连接 ${n} 个账号`,
            );
  }
  return {
    say,
    time,
    count,
    account,
    stopped,
    gone,
    group,
    companyStatus,
    product,
    zh,
    common: t.common,
    retry: say("Try again", "重试"),
    waiting: say("Waiting for your message", "等待你的消息"),
    failed: say("The apps could not be loaded.", "无法加载应用。"),
    off: say("Turn off for everyone", "为所有人关闭"),
    switchedOff: say("Switched off", "已关闭"),
    disconnect: say("Disconnect", "断开连接"),
    company: say("Apps for the company", "公司的应用"),
  };
}
