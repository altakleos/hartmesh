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
  /** Each thread there is a conversation, and a reply in it goes on. */
  const threaded = (id: string) => id === "slack";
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
  return {
    say,
    time,
    count,
    account,
    stopped,
    gone,
    group,
    threaded,
    product,
    zh,
    common: t.common,
    retry: say("Try again", "重试"),
    waiting: say("Waiting for your message", "等待你的消息"),
    failed: say("The apps could not be loaded.", "无法加载应用。"),
    switchedOff: say("Switched off", "已关闭"),
    disconnect: say("Disconnect", "断开连接"),
    removeKeys: say("Remove the keys", "移除密钥"),
    company: say("Apps for the company", "公司的应用"),
  };
}
