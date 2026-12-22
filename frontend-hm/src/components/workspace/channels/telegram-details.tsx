import { useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import type { AdminSummary } from "@/core/telegram-bots/api";
import {
  useTelegramReader,
  useTelegramSummary,
} from "@/core/telegram-bots/hooks";
import { telegramSwitchOf } from "@/core/telegram-bots/rows";

import { useAppText } from "./copy";
import { LoadFailed } from "./parts";

/** How the company's bots are doing. Numbers only: bots are personal. */
export function TelegramDetails({ focusTitle }: { focusTitle?: () => void }) {
  const { t } = useI18n();
  const { say, zh, common } = useAppText();
  const strings = t.telegramBots.admin;
  const feature = useTelegram();
  const { provider } = useTelegramReader();
  const { data, isError, refetch } = useTelegramSummary();
  if (!data)
    return isError ? (
      <LoadFailed
        again={() => {
          focusTitle?.();
          void refetch();
        }}
      />
    ) : (
      <p role="status">{common.loading}</p>
    );
  const sentence = (counts: AdminSummary) => {
    const { bots, people, polling, failing, held } = counts;
    if (!bots) return strings.none;
    const whose = say(
      `${bots} bot${bots === 1 ? "" : "s"} for ${people} ${people === 1 ? "person" : "people"}`,
      `${people} 人共 ${bots} 个机器人`,
    );
    if (telegramSwitchOf(feature, counts) !== "on")
      return (
        whose +
        say(
          `. ${bots === 1 ? "It answers" : "They answer"} again when Telegram is switched on.`,
          "。Telegram 开启后会恢复回答。",
        )
      );
    const parts = [
      polling && say(`${polling} working`, `${polling} 个正常运行`),
      failing &&
        say(
          failing === 1
            ? "1 needs its owner's attention"
            : `${failing} need their owner's attention`,
          `${failing} 个需要所有者处理`,
        ),
      held &&
        say(
          `${held} paused because access was turned off`,
          `${held} 个因访问权限被关闭而暂停`,
        ),
    ].filter(Boolean);
    return (
      whose +
      (parts.length ? (zh ? "：" : ": ") + parts.join(zh ? "，" : ", ") : "") +
      (zh ? "。" : ".")
    );
  };
  return (
    <>
      <p>{sentence(data)}</p>
      <p className="text-muted-foreground text-sm">{strings.private}</p>
      <h3 className="font-semibold">{say("Limits", "限制")}</h3>
      <p>
        {strings.limits({
          perPerson: data.limits.per_person,
          limit: data.limits.deployment,
        })}
      </p>
      <h3 className="font-semibold">{say("Voice notes", "语音消息")}</h3>
      <p>
        {data.voice === "available"
          ? strings.voiceOn({
              transcriber:
                data.voice_provider === "gemini"
                  ? t.telegramBots.transcriber.gemini
                  : t.telegramBots.transcriber.openai,
            })
          : strings.voiceOff({ provider })}
      </p>
    </>
  );
}
