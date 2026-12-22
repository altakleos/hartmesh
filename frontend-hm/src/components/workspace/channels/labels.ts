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
 * Counts accounts of every app that is not switched off, also of one that is
 * stopped or withdrawn. With only accounts of switched off apps, says they are kept.
 */
export function accountSummary(groups: Map<string, Group>, zh: boolean) {
  let working = 0,
    kept = 0;
  for (const { provider: p, connections } of groups.values())
    if (p?.configured && !p.withdrawn && p.switched_on === false)
      kept += connections.length;
    else working += connections.length;
  if (working || !kept) return accountCount(working, zh);
  return zh
    ? `保留 ${kept} 个账号`
    : `${kept} account${kept === 1 ? "" : "s"} kept`;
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
