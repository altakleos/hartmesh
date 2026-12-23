import { useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { ChannelProvider } from "@/core/channels/types";
import { useConnectionCopy } from "@/core/connections/hooks";

import { WaitingButton } from "../connections/parts";
import { TextButton } from "../connections/provider-app";
import { backFromChatApp } from "../settings/settings-dialog-store";

import { useAppText } from "./copy";
import { FootBar } from "./guide-parts";
import { Notice } from "./parts";
import { useSlackActs } from "./slack-questions";
import { useSlackWords } from "./slack-words";

/** Above the keys of the company's own app: the provider's can be used instead. */
export function SimplerWay({
  p,
  held,
  onSwitch,
}: {
  p: ChannelProvider;
  /** While keys are being saved. */
  held: boolean;
  onSwitch: () => void;
}) {
  const { copy, locale } = useConnectionCopy();
  const { say } = useAppText();
  return (
    <div className="bg-accent/50 max-w-xl space-y-2 rounded-xl border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-semibold">{copy.app.simpler}</p>
        {p.shared_app?.tested === false && (
          <Badge variant="outline" className="max-w-full whitespace-normal">
            {say("Not tested yet", "尚未测试")}
          </Badge>
        )}
      </div>
      <p className="[overflow-wrap:anywhere]">
        {[
          say("No keys to look after.", "无需管理密钥。"),
          !!p.connected_count && copy.app.everyoneStays,
        ]
          .filter(Boolean)
          .join(locale === "zh-CN" ? "" : " ")}
      </p>
      <WaitingButton
        type="button"
        variant="outline"
        className="h-auto max-w-full whitespace-normal"
        busy={held}
        onPress={onSwitch}
      >
        {copy.app.switch}
      </WaitingButton>
    </div>
  );
}

/**
 * The company's own app, which the provider's took the place of: its kept keys
 * with the way back, or the way to set one up.
 */
export function OldApp({
  p,
  own,
  onBack,
  changed,
  focusTitle,
}: {
  p: ChannelProvider;
  /** Leads to the steps for a company's own app, where that is offered. */
  own?: () => void;
  onBack: () => void;
  changed: () => void;
  focusTitle?: () => void;
}) {
  const { say } = useAppText();
  const { run } = useSlackActs();
  const words = useSlackWords();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [removed, setRemoved] = useState(false);
  // The room the keys had, so that nothing below moves up under the pointer.
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  const app = p.shared_app!;
  // Not where this page says that it cannot be used or added at the moment.
  const works = app.state === "open" || (app.state !== "ended" && !app.removed);
  async function remove() {
    setRoom(box.current?.offsetHeight ?? 0);
    setBusy(true);
    const told = await run("keys");
    setError("");
    setBusy(false);
    if (told === "done") {
      setRemoved(true);
      requestAnimationFrame(() => focusTitle?.());
    } else if (told === "changed") changed();
    else
      setError(
        told === "not-administrator"
          ? words.refusal(told)!
          : say(
              "The keys could not be removed. Try again.",
              "无法移除密钥。请重试。",
            ),
      );
  }
  let shown: ReactNode;
  if (app.kept && works)
    shown = (
      <>
        <p>
          {say(
            "Your old Slack app is off. Its keys are kept, so you can go back.",
            "旧的 Slack 应用已停用。其密钥仍保留，可随时切换回去。",
          )}
        </p>
        <div className="flex flex-wrap gap-x-5">
          <TextButton held={busy} onClick={onBack}>
            {say("Switch back", "切换回去")}
          </TextButton>
          <TextButton held={busy} onClick={() => void remove()}>
            {busy
              ? say("Removing…", "正在移除…")
              : say("Remove its keys", "移除其密钥")}
          </TextButton>
        </div>
        {error && <p role="alert">{error}</p>}
      </>
    );
  // Not where Slack is offered in no way any more: the old app would stay silent.
  else if (app.kept && p.enabled)
    shown = (
      <TextButton onClick={onBack}>
        {say("Switch back to your old app", "切换回旧应用")}
      </TextButton>
    );
  // Where the keys were removed a moment ago, nothing to press takes the place
  // of what the pointer is still on.
  else if (!app.kept && !removed && own)
    shown = (
      <TextButton onClick={own}>
        {say("Use your own Slack app instead", "改用自己的 Slack 应用")}
      </TextButton>
    );
  const said = removed && !app.kept;
  return (
    <div
      ref={box}
      style={said ? { minHeight: room } : undefined}
      className={shown || said ? "max-w-xl space-y-2 border-t pt-3" : ""}
    >
      {shown}
      <p role="status" className={said ? undefined : "sr-only"}>
        {said
          ? say("The keys of the old app are removed.", "旧应用的密钥已移除。")
          : busy
            ? say("Removing…", "正在移除…")
            : ""}
      </p>
    </div>
  );
}

export function DisconnectButton({ onPress }: { onPress: () => void }) {
  const { say } = useAppText();
  return (
    <WaitingButton
      type="button"
      variant="outline"
      className="border-bad text-bad h-auto max-w-full whitespace-normal"
      busy={false}
      onPress={onPress}
    >
      {say("Disconnect Slack", "断开 Slack")}
    </WaitingButton>
  );
}

/** "Details": where the provider's app stands, and every way out of it. */
export function SlackDetails({
  p,
  old,
  disconnect,
}: {
  p: ChannelProvider;
  /** The part about the company's own app. */
  old: ReactNode;
  disconnect: ReactNode;
}) {
  const { say, product } = useAppText();
  const words = useSlackWords();
  const app = p.shared_app!;
  const off = p.switched_on === false;
  const trouble =
    app.state === "ended"
      ? words.ended(p.connected_count ?? 0)
      : !off && !p.running && p.reason === "line-down"
        ? words.down
        : undefined;
  return (
    <div className="flex grow flex-col gap-4">
      <Notice
        tone={trouble || off ? "warn" : "ok"}
        title={
          trouble?.title ??
          say(
            `${product} is in your company's Slack.`,
            `${product} 已在贵公司的 Slack 中。`,
          )
        }
      >
        {trouble ? (
          <p className="text-sm [overflow-wrap:anywhere]">{trouble.text}</p>
        ) : (
          app.workspace && (
            <p className="text-sm [overflow-wrap:anywhere]">
              {app.workspace.name}
            </p>
          )
        )}
        {off && (
          <p className="text-sm">
            {say(
              "Slack is switched off for your company.",
              "你的公司已关闭 Slack。",
            )}
          </p>
        )}
      </Notice>
      {old}
      <FootBar>
        <Button type="button" onClick={backFromChatApp}>
          {say("Done", "完成")}
        </Button>
        {disconnect}
      </FootBar>
    </div>
  );
}
