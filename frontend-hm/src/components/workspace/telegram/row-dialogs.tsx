"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/core/i18n/hooks";
import {
  acknowledgeTelegramConflict,
  type Bot,
  disconnectAllTelegramBots,
  removeTelegramBot,
  retryTelegramBot,
  TelegramRefusal,
} from "@/core/telegram-bots/api";
import { useRefreshTelegramBots } from "@/core/telegram-bots/hooks";

import { discardTelegramConnects } from "./setup-dialog-store";
import {
  useTelegramDisconnect,
  useTelegramFailure,
} from "./use-telegram-failure";
import { WRAPS } from "./wraps";

export type TelegramRowDialogState =
  | {
      kind: "token" | "otherAccount" | "remove" | "thatWasMe" | "useHere";
      bot: Bot;
      name: string;
    }
  | { kind: "lost"; count: number };

/**
 * The title, two lines at most, and the last buttons stay in view: whatever
 * gets the focus stops between them, also where the text is large. The one
 * column never grows past the window for a long word, such as a bot's address.
 */
export const BELOW_TITLE =
  "grid-cols-[minmax(0,1fr)] scroll-pt-24! scroll-pb-20! [overflow-wrap:anywhere]";
/** A destructive one is an alert: no way out by a stray press beside it. */
function Confirm({
  title,
  address,
  body,
  button,
  destructive = false,
  onConfirm,
  onClose,
  extra,
}: {
  title: string;
  /** Tells apart two bots whose names look alike once cut. */
  address?: string;
  body: string;
  button: string;
  destructive?: boolean;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  extra?: React.ReactNode;
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const confirm = async () => {
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
      onClose();
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        {...(destructive
          ? {
              role: "alertdialog",
              showCloseButton: false,
              onInteractOutside: (event: Event) => event.preventDefault(),
            }
          : {})}
        className={BELOW_TITLE}
      >
        <DialogHeader>
          <DialogTitle className="line-clamp-2">{title}</DialogTitle>
        </DialogHeader>
        {address ? (
          <p className="text-muted-foreground text-sm">{address}</p>
        ) : null}
        <DialogDescription>{body}</DialogDescription>
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose}>
            {t.common.cancel}
          </Button>
          {extra}
          <Button
            type="button"
            variant={destructive ? "destructive" : "default"}
            className={WRAPS}
            disabled={busy}
            onClick={() => void confirm()}
          >
            {button}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The confirmations of a row and of the block for a lost phone. */
export function TelegramRowDialog({
  dialog,
  onClose,
  onPasteToken,
  onSuccess,
}: {
  dialog: Exclude<TelegramRowDialogState, { kind: "token" }>;
  onClose: () => void;
  onPasteToken: (bot: Bot, name: string) => void;
  onSuccess?: (message: string, bot?: Bot) => void;
}) {
  const { t } = useI18n();
  const strings = t.telegramBots;
  const refresh = useRefreshTelegramBots();
  const failure = useTelegramFailure();
  const { disconnect } = useTelegramDisconnect();
  const success = onSuccess ?? ((message: string) => toast.success(message));

  if (dialog.kind === "lost") {
    return (
      <Confirm
        title={strings.confirm.lost.title({ count: dialog.count })}
        body={strings.confirm.lost.body({ count: dialog.count })}
        button={strings.lost.button}
        onClose={onClose}
        onConfirm={async () => {
          // Before the request too: its answer can be lost, and the bindings
          // may be closed even so. Nothing is lost, as Open chat gets a new one.
          discardTelegramConnects();
          try {
            await disconnectAllTelegramBots();
            success(strings.toast.lost);
          } catch (error) {
            failure.show(error, "");
          }
          discardTelegramConnects();
          await refresh();
        }}
      />
    );
  }

  const { bot, name } = dialog;
  const ignored = (error: unknown, reason: string) =>
    error instanceof TelegramRefusal && error.reason === reason;

  switch (dialog.kind) {
    case "otherAccount":
      return (
        <Confirm
          title={strings.confirm.otherAccount.title}
          address={`@${bot.bot_username}`}
          body={strings.confirm.otherAccount.body({
            telegramName: bot.connected_as ?? "",
          })}
          button={strings.confirm.otherAccount.button}
          onClose={onClose}
          onConfirm={() =>
            disconnect(bot, name, () =>
              toast.success(strings.toast.disconnected),
            )
          }
        />
      );
    case "remove":
      return (
        <Confirm
          title={strings.confirm.remove.title({ name })}
          body={strings.confirm.remove.body({ name })}
          button={strings.confirm.remove.button}
          destructive
          onClose={onClose}
          onConfirm={async () => {
            try {
              await removeTelegramBot(bot.id);
              success(strings.toast.removed, bot);
            } catch (error) {
              failure.show(error, name);
            }
            await refresh();
          }}
        />
      );
    case "thatWasMe":
      return (
        <Confirm
          title={strings.confirm.thatWasMe.title}
          body={strings.confirm.thatWasMe.body}
          button={strings.confirm.thatWasMe.button}
          onClose={onClose}
          extra={
            <Button
              type="button"
              variant="outline"
              className={WRAPS}
              onClick={() => onPasteToken(bot, name)}
            >
              {strings.action.pasteToken}
            </Button>
          }
          onConfirm={async () => {
            try {
              await acknowledgeTelegramConflict(bot.id);
              toast.success(strings.toast.thatWasMe);
            } catch (error) {
              // Another tab already did it; the list shows the row as it is.
              if (!ignored(error, "no-conflict")) {
                failure.show(error, name);
              }
            }
            await refresh();
          }}
        />
      );
    case "useHere":
      return (
        <Confirm
          title={strings.confirm.useHere.title}
          body={strings.confirm.useHere.body}
          button={strings.action.useHere}
          onClose={onClose}
          onConfirm={async () => {
            try {
              const answer = await retryTelegramBot(bot.id, {
                takeOverWebhook: true,
              });
              // A channel that could not start answers too, with the webhook still in place.
              if (answer.bot.webhook_host === null) {
                toast.success(strings.toast.usedHere);
              } else {
                failure.show(null, name);
              }
            } catch (error) {
              failure.show(error, name);
            }
            await refresh();
          }}
        />
      );
  }
}
