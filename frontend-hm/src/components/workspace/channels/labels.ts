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
export function channelHeading(
  path: string,
  groups: Map<string, Group>,
  zh: boolean,
  admin: boolean,
) {
  const [first, second] = path.split("/");
  if (first === "company") {
    if (!admin) return;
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
