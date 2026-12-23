import type { SlackOutcome } from "@/core/channels/slack-app";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

import { useAppText } from "./copy";
import { Notice } from "./parts";

export const isStopped = (told: SlackOutcome | undefined) =>
  told === "sign-in-stopped" || told === "way-not-offered";

/** What is said of each thing that can come of the way to Slack. */
export function useSlackWords() {
  const { say, product } = useAppText();
  const { t } = useI18n();
  const provider =
    useBranding().providerName ??
    say("your service provider", "你的服务提供方");
  /** Whoever disconnected Slack has no accounts that could be kept. */
  const kept = (accounts: number) =>
    accounts ? say("Every account is kept. ", "所有账号都会保留。") : "";
  const whenBack = say(
    `Ask ${provider} when it comes back.`,
    `请向 ${provider} 询问何时恢复。`,
  );
  const ended = say(
    `${product} can't be used in Slack right now.`,
    `${product} 目前无法在 Slack 中使用。`,
  );
  const down = {
    title: say(
      "Slack's messages do not arrive right now.",
      "目前收不到 Slack 的消息。",
    ),
    text: say(
      `Nothing needs to be done here: it works again by itself. If this goes on, tell ${provider}.`,
      `无需任何操作，它会自动恢复。如果问题持续，请告知 ${provider}。`,
    ),
  };
  /**
   * True until somebody acts on it: it stands in the page. `again`: the button
   * to press is there; with keys in use the page has none.
   */
  function condition(
    told: SlackOutcome | undefined,
    accounts: number,
    again = true,
  ) {
    switch (told) {
      case "approval":
        return {
          title: say("Waiting for approval", "等待批准"),
          text:
            say(
              "An owner of your Slack was asked. Slack tells you when it is approved.",
              "已向贵公司 Slack 的所有者发出请求。批准后 Slack 会通知你",
            ) +
            (again
              ? say(" Then press the button again.", "，然后请再次点击按钮。")
              : say("", "。")),
        };
      case "workspace-taken":
        return {
          title: say(
            "This Slack is already connected elsewhere.",
            "此 Slack 已在别处连接。",
          ),
          text: say(
            `It can belong to one ${product} only. Disconnect it there first, or ask ${provider}.`,
            `它只能属于一个 ${product}。请先在那里断开，或联系 ${provider}。`,
          ),
        };
      case "organisation":
        return {
          title: say(
            `${product} can't be added to a whole Slack organisation.`,
            `无法将 ${product} 添加到整个 Slack 组织。`,
          ),
          text: say(
            "Choose one workspace in Slack.",
            "请在 Slack 中选择一个工作区。",
          ),
        };
      case "sign-in-stopped":
      case "way-not-offered":
        return {
          title: say(
            `${product} can't be added to Slack right now.`,
            `目前无法将 ${product} 添加到 Slack。`,
          ),
          text: kept(accounts) + whenBack,
        };
    }
  }
  /** Answers a press, or a return: it stands beside the button. */
  function refusal(told: SlackOutcome | undefined, again = true) {
    const press = again
      ? say(" Press the button again.", "请再次点击按钮。")
      : "";
    switch (told) {
      case "declined":
        return say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        );
      case "state-expired":
        return (
          say(
            "Slack was not added, because it took longer than 15 minutes.",
            "未添加 Slack，因为操作超过了 15 分钟。",
          ) + press
        );
      case "state-invalid":
        return (
          say(
            "Slack was not added, and nothing was changed.",
            "未添加 Slack，也未做任何更改。",
          ) + press
        );
      case "app-changed":
        return say(
          "Nothing was done, because this question is no longer open. This page shows how Slack is now.",
          "未执行任何操作，因为这个问题已失效。此页面显示的是 Slack 当前的状态。",
        );
      case "not-administrator":
        return t.connections.refusals["not-administrator"];
      case "sign-in-unreachable":
        return say(
          `Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell ${provider}.`,
          `目前无法添加 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 ${provider}。`,
        );
    }
  }
  return {
    condition,
    refusal,
    down,
    ended: (accounts: number) => ({
      title: ended,
      text: kept(accounts) + whenBack,
    }),
    /** On the row of an app that is on and does not run. */
    row: (
      state: "ended" | "removed" | "down",
      accounts: number,
      add: boolean,
    ) =>
      state === "down"
        ? down.title + say(" ", "") + down.text
        : state === "ended"
          ? ended +
            say(" ", "") +
            kept(accounts) +
            say("Open “Details”.", "请打开“详情”。")
          : say(
              `${product} was removed in Slack, so nothing is answered. Open “Details”${add ? " and add it again" : ""}.`,
              `${product} 已在 Slack 中被移除，因此不会回复。请打开“详情”${add ? "重新添加" : ""}。`,
            ),
    removed: say(
      `${product} was removed in Slack. Add it again, and everything works as before.`,
      `${product} 已在 Slack 中被移除。重新添加后一切照旧。`,
    ),
    /** Somebody else was faster, and it is no longer there to be done. */
    changed: say(
      "Nothing was done, because Slack was changed in the meantime. This page shows how it is now.",
      "未执行任何操作，因为 Slack 在此期间已被更改。此页面显示的是当前状态。",
    ),
    notDisconnected: say(
      `Slack could not be disconnected right now, so nothing was changed. Try again in a few minutes. If it goes on, tell ${provider}.`,
      `目前无法断开 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 ${provider}。`,
    ),
    lost: say("That did not work. Try again.", "操作未成功。请重试。"),
  };
}

export const Condition = ({ title, text }: { title: string; text: string }) => (
  <Notice title={title}>
    <p className="text-sm [overflow-wrap:anywhere]">{text}</p>
  </Notice>
);
