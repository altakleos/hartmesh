import { useI18n } from "../hooks";
import type { Locale } from "../locale";

// Its own module, so that only the pages which show these words carry them.
export type ChannelsTranslations = {
  title: string;
  connect: string;
  modify: string;
  reconnect: string;
  disconnect: string;
  connected: string;
  notConnected: string;
  pending: string;
  revoked: string;
  disabled: string;
  unconfigured: string;
  unavailable: string;
  unavailableShort: string;
  tryAgain: string;
  setupTitle: (name: string) => string;
  unlink: (name: string) => string;
  restoreNotifications: string;
  connectAnother: string;
  askAdmin: string;
  disable: (name: string) => string;
  settingsChanged: string;
  checkValues: string;
  codeLimit: string;
  credentialStorage: string;
  workspaceId: (id: string) => string;
  accountId: (id: string) => string;
  connectionId: (id: string) => string;
  disabling: (name: string) => string;
  disableTitle: (name: string) => string;
  disableImpact: (name: string) => string;
  saved: string;
  unconfirmed: string;
  bindingTitle: (name: string) => string;
  setupEditTitle: (name: string) => string;
  setupDescription: string;
  saveAndConnect: string;
  saveChanges: string;
  descriptions: Record<string, string>;
  connectedAs: (name: string) => string;
};

const english = (product: string): ChannelsTranslations => ({
  title: "Channels",
  connect: "Connect",
  modify: "Modify",
  reconnect: "Reconnect",
  disconnect: "Disconnect",
  connected: "Connected",
  notConnected: "Not connected",
  pending: "Pending",
  revoked: "Disconnected",
  disabled: "Disabled",
  unconfigured: "Not configured",
  unavailable: "Channel connections are unavailable right now.",
  unavailableShort: "Unavailable",
  tryAgain: "Try again",
  setupTitle: (name: string) => `Connect ${name}`,
  unlink: (name: string) => `Disconnect ${name}`,
  restoreNotifications: "Reconnect for notifications",
  connectAnother: "Connect another account",
  askAdmin: "Ask an administrator to set up this channel.",
  disable: (name: string) => `Turn off ${name} for everyone`,
  settingsChanged:
    "The channel settings changed. Reload Settings before requesting another code.",
  checkValues: "Could not set up this channel. Check the values and try again.",
  codeLimit:
    "Too many connection codes are still active. Use an existing code or wait for one to expire before trying again.",
  credentialStorage:
    "Could not confirm that the settings were saved. Ask support to check credential storage before trying again.",
  workspaceId: (id: string) => `Workspace ID ${id}`,
  accountId: (id: string) => `Account ID ${id}`,
  connectionId: (id: string) => `Connection ID ${id}`,
  disabling: (name: string) => `Turning off ${name} for everyone…`,
  disableTitle: (name: string) => `Turn off ${name} for everyone?`,
  disableImpact: (name: string) =>
    `This removes the shared settings for ${name} and disconnects every account using this channel. Everyone will need to connect again after setup.`,
  saved: "Channel settings saved.",
  unconfirmed:
    "Could not confirm the change. Check your connections before trying again.",
  bindingTitle: (name: string) => `Connect your ${name} account`,
  setupEditTitle: (name: string) => `Modify ${name}`,
  setupDescription:
    "Enter the values needed by this server process. They are not written to config.yaml.",
  saveAndConnect: "Save and connect",
  saveChanges: "Save changes",
  descriptions: {
    buzz: `Buzz channels and direct messages through your ${product} agent.`,
    telegram: `Telegram direct messages through your ${product} bot.`,
    slack: "Slack workspace messages and mentions.",
    discord: `Discord server messages through your ${product} bot.`,
    feishu: `Feishu and Lark messages through your ${product} app.`,
    dingtalk: `DingTalk Stream Push messages through your ${product} bot.`,
    wechat: `WeChat iLink messages through your ${product} bot.`,
    wecom: `WeCom messages through your ${product} AI bot.`,
  },
  connectedAs: (name: string) => `Connected as ${name}.`,
});

const chinese = (product: string): ChannelsTranslations => ({
  title: "渠道",
  connect: "连接",
  modify: "修改",
  reconnect: "重新连接",
  disconnect: "断开连接",
  connected: "已连接",
  notConnected: "未连接",
  pending: "待完成",
  revoked: "已断开",
  disabled: "已停用",
  unconfigured: "未配置",
  unavailable: "当前无法使用渠道连接。",
  unavailableShort: "不可用",
  tryAgain: "再试一次",
  setupTitle: (name: string) => `连接 ${name}`,
  unlink: (name: string) => `断开 ${name} 的连接`,
  restoreNotifications: "重新连接以接收通知",
  connectAnother: "连接另一个账号",
  askAdmin: "请联系管理员设置此渠道。",
  disable: (name: string) => `为所有人停用 ${name}`,
  settingsChanged: "渠道设置已更改。请重新加载“设置”，然后再申请连接码。",
  checkValues: "未能设置此渠道。请检查输入的值后重试。",
  codeLimit: "有效的连接码过多。请使用现有的连接码，或等待其中一个过期后再试。",
  credentialStorage:
    "无法确认设置是否已保存。请联系支持人员检查凭据存储，然后重试。",
  workspaceId: (id: string) => `工作区 ID ${id}`,
  accountId: (id: string) => `账号 ID ${id}`,
  connectionId: (id: string) => `连接 ID ${id}`,
  disabling: (name: string) => `正在为所有人停用 ${name}…`,
  disableTitle: (name: string) => `为所有人停用 ${name}？`,
  disableImpact: (name: string) =>
    `此操作会移除 ${name} 的共享设置，并断开通过此渠道连接的所有账号。重新设置后，所有人都需要重新连接。`,
  saved: "渠道设置已保存。",
  unconfirmed: "无法确认更改是否成功。请先检查连接状态，再决定是否重试。",
  bindingTitle: (name: string) => `连接你的 ${name} 账号`,
  setupEditTitle: (name: string) => `修改 ${name}`,
  setupDescription:
    "填写当前服务进程需要的配置值。这些内容不会写入 config.yaml。",
  saveAndConnect: "保存并连接",
  saveChanges: "保存修改",
  descriptions: {
    buzz: `通过 ${product} 智能体接收 Buzz 频道消息和私聊。`,
    telegram: `通过 ${product} Bot 接收 Telegram 私聊消息。`,
    slack: "接收 Slack 工作区消息和提及。",
    discord: `通过 ${product} Bot 接收 Discord 服务器消息。`,
    feishu: `通过 ${product} 应用接收飞书和 Lark 消息。`,
    dingtalk: `通过 ${product} Bot 接收钉钉 Stream Push 消息。`,
    wechat: `通过 ${product} Bot 接收微信 iLink 消息。`,
    wecom: `通过 ${product} AI Bot 接收企业微信消息。`,
  },
  connectedAs: (name: string) => `已连接为 ${name}。`,
});

export function channelsTranslations(
  locale: Locale,
  product: string,
): ChannelsTranslations {
  return (locale === "zh-CN" ? chinese : english)(product);
}

export function useChannelsCopy(): ChannelsTranslations {
  const { locale, t } = useI18n();
  return channelsTranslations(locale, t.pages.appName);
}
