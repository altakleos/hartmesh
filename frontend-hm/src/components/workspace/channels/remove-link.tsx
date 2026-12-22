import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode, type RefObject } from "react";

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

type Removal = {
  p: ChannelProvider;
  /** One account of the reader's. Without it, the company's keys go. */
  row?: ChannelConnection;
  other?: boolean;
  children?: ReactNode;
  done: () => void;
  focusTitle?: () => void;
};

export function RemoveLink(props: Removal) {
  const { disconnect, removeKeys } = useAppText();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <>
      <Button
        ref={button}
        aria-describedby={props.row ? "account-" + props.row.id : undefined}
        variant="outline"
        className="h-auto max-w-full whitespace-normal"
        onClick={() => setOpen(true)}
      >
        {props.row ? disconnect : removeKeys}
      </Button>
      <RemoveDialog {...props} open={open} setOpen={setOpen} opener={button} />
    </>
  );
}

export function RemoveDialog({
  p,
  row,
  other,
  children,
  done,
  focusTitle,
  open,
  setOpen,
  opener,
}: Removal & {
  open: boolean;
  setOpen: (open: boolean) => void;
  opener: RefObject<HTMLButtonElement | null>;
}) {
  const { say, product, group, disconnect, removeKeys, common, retry } =
    useAppText();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false),
    [failed, setFailed] = useState(false);
  const cancel = useRef<HTMLButtonElement>(null),
    success = useRef(false);
  const name = p.display_name,
    n = p.connected_count;
  const chat = group(p.provider);
  async function confirm() {
    if (busy) return;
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
  const cancelButton = (
    <Button
      key="cancel"
      variant="outline"
      ref={cancel}
      disabled={busy}
      onClick={() => setOpen(false)}
    >
      {common.cancel}
    </Button>
  );
  const confirmButton = (
    <Button
      key="confirm"
      className="h-auto whitespace-normal"
      variant="destructive"
      // The focus stays here for the outcome of a press by keyboard.
      aria-disabled={busy}
      onClick={() => void confirm()}
    >
      {busy
        ? row
          ? common.loading
          : say("Removing…", "正在移除…")
        : failed
          ? retry
          : row
            ? disconnect
            : removeKeys}
    </Button>
  );
  return (
    <>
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
            success.current = false;
            setFailed(false);
            cancel.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (success.current) {
              focusTitle?.();
            } else opener.current?.focus({ preventScroll: true });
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
              : say(`Remove the ${name} keys?`, `移除 ${name} 的密钥？`)}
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
                      (n === 1
                        ? "The saved keys are deleted, and the connected account is disconnected."
                        : n
                          ? `The saved keys are deleted, and all ${n} connected accounts are disconnected.`
                          : "The saved keys are deleted.") +
                        ` To use ${name} again, an administrator enters keys and each person connects again. Conversations stay in Chats.`,
                      (n
                        ? `已保存的密钥将被删除，已连接的 ${n} 个账号将断开连接。`
                        : "已保存的密钥将被删除。") +
                        `要再次使用 ${name}，管理员需要输入密钥，每个人需要重新连接。对话仍保留在聊天中。`,
                    )}
                  </p>
                  {!p.withdrawn && p.switched_on !== false && (
                    <p>
                      {say(
                        `To stop ${name} for a while, switch it off instead. Nothing is lost then.`,
                        `如果只想暂停 ${name}，请改为关闭它，这样不会丢失任何内容。`,
                      )}
                    </p>
                  )}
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
                : say(
                    `The ${name} keys could not be removed.`,
                    `无法移除 ${name} 的密钥。`,
                  )}
            </p>
          )}
          {row ? (
            <div className="flex flex-wrap gap-2">
              {cancelButton}
              {confirmButton}
            </div>
          ) : (
            <div className="flex flex-col gap-2">
              {confirmButton}
              {cancelButton}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
