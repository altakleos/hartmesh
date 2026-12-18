import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  disconnectChannelConnection,
  disconnectChannelProvider,
} from "@/core/channels/api";
import {
  channelProviderQueryKey,
  channelConnectionsQueryKey,
  reconcileChannels,
  withDeadline,
} from "@/core/channels/hooks";
import type {
  ChannelProvider,
  ChannelProvidersResponse,
  ChannelConnection,
} from "@/core/channels/types";

import { useAppText } from "./copy";

export function RemoveLink({
  p,
  row,
  other,
  children,
  done,
  focusTitle,
}: {
  p: ChannelProvider;
  row?: ChannelConnection;
  other?: boolean;
  children?: ReactNode;
  done: () => void;
  focusTitle?: () => void;
}) {
  const { say, product, group, disconnect, off, common, retry } = useAppText();
  const client = useQueryClient();
  const [open, setOpen] = useState(false),
    [busy, setBusy] = useState(false),
    [failed, setFailed] = useState(false);
  const button = useRef<HTMLButtonElement>(null),
    cancel = useRef<HTMLButtonElement>(null),
    success = useRef(false);
  const name = p.display_name,
    n = p.connected_count;
  const chat = group(p.provider);
  const label = row ? disconnect : off;
  async function confirm() {
    setBusy(true);
    setFailed(false);
    let removed = false;
    try {
      await withDeadline(
        (signal) =>
          row
            ? disconnectChannelConnection(row.id, signal)
            : disconnectChannelProvider(p.provider, signal).then(
                () => undefined,
              ),
        20000,
      );
      removed = true;
    } catch {
      /* An interrupted response can follow a committed change. */
    }
    await reconcileChannels(client);
    const fresh = row
      ? client.getQueryState<ChannelConnection[]>(channelConnectionsQueryKey)
      : client.getQueryState<ChannelProvidersResponse>(channelProviderQueryKey);
    if (fresh?.status === "success" && fresh.data) {
      const data = fresh.data;
      if (Array.isArray(data))
        removed = !data.some(
          (x) => x.id === row?.id && x.status === "connected",
        );
      else if (data.enabled)
        removed = !data.providers.some(
          (x) =>
            x.provider === p.provider && (x.configured || x.connected_count),
        );
    }
    setBusy(false);
    if (!removed) {
      setFailed(true);
      return;
    }
    if (fresh?.status !== "success") {
      if (!row)
        client.setQueryData<ChannelProvidersResponse>(
          channelProviderQueryKey,
          (old) =>
            old && {
              ...old,
              providers: old.providers.map((item) =>
                item.provider === p.provider
                  ? {
                      ...item,
                      configured: false,
                      running: false,
                      connected_count: 0,
                      credential_values: {},
                    }
                  : item,
              ),
            },
        );
    }
    if (
      client.getQueryState(channelConnectionsQueryKey)?.status !== "success"
    ) {
      client.setQueryData<ChannelConnection[]>(
        channelConnectionsQueryKey,
        (old) =>
          old?.filter((item) =>
            row ? item.id !== row.id : item.provider !== p.provider,
          ),
      );
    }
    success.current = true;
    done();
    setOpen(false);
    requestAnimationFrame(() => focusTitle?.());
  }
  return (
    <>
      <Button
        ref={button}
        aria-describedby={row ? "account-" + row.id : undefined}
        variant="outline"
        className="h-auto max-w-full whitespace-normal"
        onClick={() => {
          success.current = false;
          setFailed(false);
          setOpen(true);
        }}
      >
        {label}
      </Button>
      <Dialog
        open={open}
        lockBack={busy}
        onOpenChange={(next) => {
          if (!busy) setOpen(next);
        }}
      >
        <DialogContent
          showCloseButton={false}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            cancel.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (success.current) {
              focusTitle?.();
            } else button.current?.focus({ preventScroll: true });
          }}
        >
          <DialogTitle>
            {row
              ? chat
                ? say("Disconnect this chat?", "断开此聊天的连接？")
                : say(
                    `Disconnect this ${name} account?`,
                    `断开此 ${name} 账号的连接？`,
                  )
              : say(`Turn ${name} off for everyone?`, `为所有人关闭 ${name}？`)}
          </DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-3 [overflow-wrap:anywhere]">
              {children}
              {row ? (
                <>
                  {p.provider === "buzz" ? (
                    <p>
                      {say(
                        `This removes the link to your account. ${product} may go on answering in Buzz; an administrator decides that.`,
                        `这会移除与你账号的关联。${product} 可能继续在 Buzz 中回复，具体由管理员决定。`,
                      )}
                    </p>
                  ) : (
                    <>
                      <p>
                        {chat
                          ? say(
                              `${product} stops answering new messages from this chat.`,
                              `${product} 将不再回复此聊天中的新消息。`,
                            )
                          : say(
                              `${product} stops answering new messages from this account.`,
                              `${product} 将不再回复此账号的新消息。`,
                            )}
                      </p>
                      {other &&
                        ["discord", "dingtalk"].includes(p.provider) && (
                          <p>
                            {say(
                              `Your other connections in ${name} stay.`,
                              `你在 ${name} 中的其他连接将保留。`,
                            )}
                          </p>
                        )}
                      {p.proactive_notifications && (
                        <p>
                          {say(
                            "It also gets no more messages about your scheduled tasks.",
                            "也将不再收到你的定时任务消息。",
                          )}
                        </p>
                      )}
                      <p>
                        {say(
                          "Your conversations stay in Chats. You can connect it again.",
                          "对话仍保留在聊天中。你可以重新连接。",
                        )}
                      </p>
                    </>
                  )}
                </>
              ) : (
                <>
                  <p>
                    {say(
                      n === 1
                        ? `The connected account stops working at once, and the saved ${name} keys are deleted.`
                        : `All ${n} connected accounts stop working at once, and the saved ${name} keys are deleted.`,
                      `全部 ${n} 个已连接的账号将立即停止工作，已保存的 ${name} 密钥将被删除。`,
                    )}
                  </p>
                  <p>
                    {say(
                      "To turn it on again, an administrator enters the keys again and each person connects again. Conversations stay in Chats.",
                      "要重新开启，管理员需要重新输入密钥，每个人需要重新连接。对话仍保留在聊天中。",
                    )}
                  </p>
                </>
              )}
            </div>
          </DialogDescription>
          {failed && (
            <p role="alert">
              {row
                ? say(
                    "This account could not be disconnected.",
                    "无法断开此账号的连接。",
                  )
                : say(`${name} could not be turned off.`, `无法关闭 ${name}。`)}
            </p>
          )}
          <div
            className={
              row ? "flex flex-wrap gap-2" : "flex flex-col-reverse gap-2"
            }
          >
            <Button
              variant="outline"
              ref={cancel}
              disabled={busy}
              onClick={() => setOpen(false)}
            >
              {common.cancel}
            </Button>
            <Button
              className="h-auto whitespace-normal"
              variant="destructive"
              disabled={busy}
              onClick={() => void confirm()}
            >
              {busy ? common.loading : failed ? retry : label}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
