import { useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { useStartingApps } from "@/core/channels/hooks";

import { ConfirmButton } from "../confirm-button";
import { ServiceTile } from "../connections/parts";
import { LowRow } from "../settings/low-row";

import { useAppText } from "./copy";

export function CompanyRow({
  id,
  name,
  picture,
  bot = false,
  keyless = false,
  count,
  on,
  configured = true,
  withdrawn = false,
  unverified = false,
  locked,
  warning,
  open,
  tell,
  change,
}: {
  id: string;
  name: string;
  picture?: string | null;
  /** What people connect here: a bot of their own, or an account. */
  bot?: boolean;
  /** The company has no keys to change here: its page only tells how it stands. */
  keyless?: boolean;
  count: number;
  on: boolean;
  configured?: boolean;
  withdrawn?: boolean;
  unverified?: boolean;
  /** Stands for the state, and leaves the row without a switch. */
  locked?: string;
  warning?: ReactNode;
  open: (button: HTMLButtonElement) => void;
  /** A second link, "Tell the others". */
  tell?: () => void;
  /** Resolves to whether the switch now stands where it was asked to. */
  change: (on: boolean) => Promise<boolean>;
}) {
  const { say, zh, common, gone, switchedOff, removeKeys } = useAppText();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  // What was refused says nothing once the switch stands elsewhere.
  const [refusedAt, setRefusedAt] = useState(on);
  if (refusedAt !== on) {
    setRefusedAt(on);
    setRefusal("");
  }
  const { isStarting, begin, end } = useStartingApps();
  const control = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);

  const unit = bot ? "bot" : "account";
  const units = unit + (count === 1 ? "" : "s");
  const cn = bot ? "机器人" : "账号";
  const state =
    locked ??
    (withdrawn
      ? gone
      : !configured
        ? say("Not set up", "未设置")
        : on
          ? count
            ? say(`${count} ${units} connected`, `已连接 ${count} 个${cn}`)
            : say("Nobody has connected yet", "还没有人连接")
          : count
            ? switchedOff +
              say(` · ${count} ${units} kept`, ` · 保留 ${count} 个${cn}`)
            : switchedOff);
  const label =
    bot || keyless
      ? say("Details", "详情")
      : withdrawn
        ? removeKeys
        : configured
          ? say("Change setup", "更改设置")
          : say("Set up", "设置");

  async function apply(next: boolean) {
    if (busy) return;
    setBusy(true);
    setRefusal("");
    // Before the answer: the list can show the app on while accounts are read.
    if (next) begin(id);
    const done = await change(next);
    if (done && next) begin(id);
    else end(id);
    setBusy(false);
    setAsking(false);
    if (!done)
      setRefusal(
        next
          ? say(
              `${name} could not be switched on. Try again.`,
              `无法开启 ${name}。请重试。`,
            )
          : say(
              `${name} could not be switched off. Try again.`,
              `无法关闭 ${name}。请重试。`,
            ),
      );
  }

  return (
    <>
      <LowRow
        name={name}
        state={state}
        linkSubject={name}
        separator={zh ? "：" : ": "}
        picture={<ServiceTile name={name} picture={picture} />}
        mark={
          unverified ? (
            <Badge variant="outline" className="max-w-full whitespace-normal">
              {say("Not tested yet", "尚未测试")}
            </Badge>
          ) : null
        }
        warning={isStarting(id) ? undefined : warning}
        refusal={refusal}
        links={[
          { label, onClick: open },
          ...(tell
            ? [{ label: say("Tell the others", "告诉其他人"), onClick: tell }]
            : []),
        ]}
        control={
          locked || withdrawn ? null : (
            <Switch
              ref={control}
              checked={on}
              aria-label={say(
                `Switch ${name} on for the company`,
                `为公司开启 ${name}`,
              )}
              aria-disabled={busy}
              onCheckedChange={(next) => {
                const button = control.current!;
                // WebKit leaves the focus elsewhere when a button is pressed.
                button.focus({ preventScroll: true });
                if (busy) return;
                if (!configured) open(button);
                else if (next) void apply(true);
                else setAsking(true);
              }}
            />
          )
        }
      />
      <Dialog
        open={asking}
        lockBack={busy}
        onOpenChange={(next) => {
          if (!busy) setAsking(next);
        }}
      >
        <DialogContent
          showCloseButton={false}
          returnFocus={control}
          className="[overflow-wrap:anywhere]"
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            cancel.current?.focus();
          }}
        >
          <DialogTitle>
            {say(`Switch ${name} off?`, `关闭 ${name}？`)}
          </DialogTitle>
          <DialogDescription>
            {!count
              ? say(`Nobody can connect ${name}.`, `将无人能连接 ${name}。`)
              : count === 1
                ? say(
                    `Nobody can connect ${name}, and the one connected ${unit} stops working at once. It is kept: switching ${name} on again brings it back. Messages sent in between are not answered.`,
                    `将无人能连接 ${name}，已连接的 1 个${cn}会立即停止使用。该${cn}会保留，重新开启 ${name} 后即可恢复。期间发送的消息不会得到回复。`,
                  )
                : say(
                    `Nobody can connect ${name}, and all ${count} connected ${units} stop working at once. They are kept: switching ${name} on again brings them back. Messages sent in between are not answered.`,
                    `将无人能连接 ${name}，已连接的 ${count} 个${cn}会立即停止使用。这些${cn}会保留，重新开启 ${name} 后即可恢复。期间发送的消息不会得到回复。`,
                  )}
          </DialogDescription>
          <div className="flex flex-col gap-2">
            <ConfirmButton
              variant="destructive"
              className="h-auto whitespace-normal"
              aria-disabled={busy}
              onClick={() => void apply(false)}
            >
              {busy
                ? say("Switching off…", "正在关闭…")
                : say("Switch off", "关闭")}
            </ConfirmButton>
            <Button
              variant="outline"
              ref={cancel}
              disabled={busy}
              onClick={() => setAsking(false)}
            >
              {common.cancel}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
