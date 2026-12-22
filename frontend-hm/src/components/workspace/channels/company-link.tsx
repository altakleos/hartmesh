import type { ChannelProvider } from "@/core/channels/types";
import { useTelegram } from "@/core/features/hooks";
import { useTelegramSummary } from "@/core/telegram-bots/hooks";
import { sectionNoticeOf, telegramSwitchOf } from "@/core/telegram-bots/rows";

import type { Group } from "../settings/use-settings-channels";

import { useAppText } from "./copy";
import { AppRow, PANEL } from "./parts";

/** Only an administrator's answer counts accounts; what the client adds has none. */
export function companyApps(groups: Map<string, Group>): ChannelProvider[] {
  return [...groups.values()].flatMap(({ provider }) =>
    provider &&
    provider.provider !== "telegram" &&
    provider.connected_count !== undefined
      ? [provider]
      : [],
  );
}

export const isOn = (p: ChannelProvider) =>
  !p.withdrawn && p.configured && p.switched_on !== false;

export function CompanyLink({
  groups,
  telegramKnown,
  pendingList,
}: {
  groups: Map<string, Group>;
  telegramKnown: boolean;
  pendingList: boolean;
}) {
  const { say, company } = useAppText();
  const feature = useTelegram();
  const counts = useTelegramSummary();
  const apps = companyApps(groups).filter((p) => !p.withdrawn);
  const running = apps.filter(isOn);
  const telegram =
    telegramKnown && telegramSwitchOf(feature, counts.data) === "on";
  const on = running.length + Number(telegram);
  const all = apps.length + Number(telegramKnown);
  const faulty =
    running.filter((p) => !p.running).length +
    Number(telegram && sectionNoticeOf(feature, false) !== null);
  const first = on
    ? say(`${on} of ${all} switched on`, `已开启 ${on} 项，共 ${all} 项`)
    : say("None switched on", "尚未开启任何应用");
  const rest = faulty
    ? say(
        `, ${faulty} ${faulty === 1 ? "needs" : "need"} attention`,
        `，${faulty} 项需要处理`,
      )
    : "";
  const unknown = pendingList || (telegramKnown && counts.isLoading);
  return (
    <>
      <h3 className="font-semibold">
        {say("For administrators", "管理员专用")}
      </h3>
      <div className={PANEL}>
        <AppRow
          path="company"
          name={company}
          summary={unknown ? undefined : first + rest}
        />
      </div>
    </>
  );
}
