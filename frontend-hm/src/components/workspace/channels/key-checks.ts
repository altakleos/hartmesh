import type {
  ChannelCredentialField,
  ChannelSetupReason,
} from "@/core/channels/types";

const CHINESE: Record<string, string> = {
  bot_token: "机器人令牌",
  app_token: "应用令牌",
  bot_username: "机器人用户名",
  app_id: "应用 ID",
  app_secret: "应用密钥",
  client_id: "客户端 ID",
  client_secret: "客户端密钥",
  bot_secret: "机器人密钥",
  bot_id: "机器人 ID",
  private_key: "私钥（十六进制或 nsec）",
  relay_url: "中继地址",
};

export const fieldLabel = (field: ChannelCredentialField, zh: boolean) =>
  zh ? (CHINESE[field.name] ?? field.label) : field.label;

export interface KeyFault {
  code: ChannelSetupReason;
  fields: string[];
}

/**
 * The server's check of pasted keys, made before anything is sent: only where
 * the pack says how a key begins. `values` are trimmed. `stored` is what the
 * fields were filled with: a text left as it was is not judged again.
 */
export function checkKeys(
  fields: ChannelCredentialField[],
  begins: Record<string, string>,
  values: Record<string, string>,
  stored: Record<string, string> = {},
): KeyFault | null {
  if (!Object.keys(begins).length) return null;
  const empty = fields
    .filter((field) => field.required && !values[field.name])
    .map((field) => field.name);
  if (empty.length) return { code: "keys-missing", fields: empty };
  const starts = (name: string, key: string) =>
    (values[name] ?? "").startsWith(begins[key]!);
  const kept = ({ name, type }: ChannelCredentialField) =>
    type !== "password" && values[name] === (stored[name] ?? "").trim();
  const wrong = fields
    .filter((field) => !kept(field))
    .map((field) => field.name)
    .filter((name) => begins[name] && !starts(name, name));
  if (!wrong.length) return null;
  const looks = (name: string) =>
    Object.keys(begins).find((other) => other !== name && starts(name, other));
  const [a = "", b = ""] = wrong;
  if (
    wrong.length === 2 &&
    looks(a) === b &&
    looks(b) === a &&
    values[a] !== values[b]
  )
    return { code: "keys-swapped", fields: wrong };
  const repeated = wrong.filter((name) => {
    const other = looks(name);
    return other && values[other] === values[name];
  });
  return repeated.length
    ? { code: "key-repeated", fields: repeated }
    : { code: "key-wrong", fields: wrong };
}

/** `key name` as it stands inside an English sentence. */
const inside = (label: string) =>
  label.charAt(0).toLowerCase() + label.slice(1);

/**
 * What a fault of the pasted keys says, or nothing where the page does not
 * know enough to say it. `order` is the fields as they stand on the screen.
 */
export function keySentence(
  { code, fields: at }: KeyFault,
  fields: ChannelCredentialField[],
  begins: Record<string, string>,
  values: Record<string, string>,
  order: string[],
  zh: boolean,
) {
  const name = (key: string) => {
    const field = fields.find((item) => item.name === key);
    if (!field) return "";
    return zh ? fieldLabel(field, true) : inside(field.label);
  };
  const first = order.find((key) => at.includes(key)) ?? "";
  if (code === "keys-missing") {
    const one = fields.filter((field) => field.required).length === 1;
    return zh
      ? one
        ? "请输入密钥。"
        : "请输入两个密钥。"
      : one
        ? "Enter the key."
        : "Enter both keys.";
  }
  if (code === "keys-swapped") {
    const [a = "", b = ""] = at;
    if (!begins[a] || !begins[b]) return;
    return zh
      ? `两个密钥填反了。${name(a)}以 ${begins[a]} 开头，${name(b)}以 ${begins[b]} 开头。`
      : `The two keys are the wrong way round. The ${name(a)} begins with ${begins[a]}, the ${name(b)} with ${begins[b]}.`;
  }
  const start = begins[first];
  if (!start) return;
  if (code === "key-repeated") {
    const other = Object.keys(begins).find(
      (key) => key !== first && values[key] === values[first],
    );
    if (!other) return;
    return zh
      ? `这里又是${name(other)}。${name(first)}以 ${start} 开头。`
      : `This is the ${name(other)} again. The ${name(first)} begins with ${start}.`;
  }
  if (code !== "key-wrong") return;
  const article = /^[aeiou]/i.test(name(first)) ? "an" : "a";
  return zh
    ? `这不是${name(first)}。它以 ${start} 开头。`
    : `This is not ${article} ${name(first)}. It begins with ${start}.`;
}

/** The service's answer, for a pack that has no text of its own for it. */
export function refusalSentence(
  reason: ChannelSetupReason | undefined,
  app: string,
  zh: boolean,
) {
  switch (reason) {
    case "bot-token-refused":
      return zh
        ? `${app} 拒绝了机器人令牌。请重新复制。`
        : `${app} refused the bot token. Copy it again.`;
    case "app-token-refused":
      return zh
        ? `${app} 拒绝了应用令牌。请重新复制。`
        : `${app} refused the app token. Copy it again.`;
    case "app-token-scope":
      return zh
        ? "应用令牌缺少一项权限。请创建带有该权限的新令牌。"
        : "The app token lacks a permission. Make a new one with it.";
    case "no-connection":
      return zh
        ? `${app} 接受了密钥，但没有建立连接。请在 ${app} 中检查应用的设置。`
        : `${app} accepts the keys but opens no connection. Check the app's settings there.`;
    default:
      return zh
        ? `${app} 未能使用这些密钥启动。请检查后重新保存。`
        : `${app} did not start with these keys. Check them and save again.`;
  }
}
