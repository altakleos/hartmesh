"use client";

import {
  CheckIcon,
  EllipsisIcon,
  ExternalLinkIcon,
  MessageSquareIcon,
  PencilIcon,
  TrashIcon,
} from "lucide-react";
import { useCallback, useId, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ExecutionNotice,
  ProviderSupportLink,
} from "@/components/workspace/instances/execution-notice";
import { usePersonName } from "@/components/workspace/person-name";
import type { SynthView } from "@/core/agent-instances/synths";
import type { ExecutionReason } from "@/core/features/api";
import { useBranding, useStorage } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import {
  applyTelegramProfile,
  type Bot,
  retryTelegramBot,
} from "@/core/telegram-bots/api";
import {
  useRefreshTelegramBots,
  useTelegramReader,
} from "@/core/telegram-bots/hooks";
import {
  liveConnectOf,
  type RowView,
  type TargetRow,
} from "@/core/telegram-bots/rows";
import { type TelegramKey, telegramText } from "@/core/telegram-bots/text";
import { displayNameOf } from "@/core/telegram-bots/username";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";
import { cn } from "@/lib/utils";

import { BotPicture } from "./bot-picture";
import type { TelegramRowDialogState } from "./row-dialogs";
import { openTelegramSetup, useTelegramPageState } from "./setup-dialog-store";
import { useTelegramConnect, useTelegramFailure } from "./use-telegram-failure";

const NAME_MAX = 64;
const MENU_HIDDEN_ROWS = new Set([1, 5]);
const menuIcons = {
  "action.pasteToken": PencilIcon,
  "action.applyProfile": CheckIcon,
  "action.otherAccount": MessageSquareIcon,
  "action.remove": TrashIcon,
};
/** A button holds its words on one line, and a name can be long enough to leave the row. */
const WRAPS =
  "h-auto min-h-[var(--control-target-size)] max-w-full py-1 whitespace-normal";

function menuOf(bot: Bot, row: number): (keyof typeof menuIcons)[] {
  const live = !MENU_HIDDEN_ROWS.has(row);
  return [
    ...(live ? (["action.pasteToken"] as const) : []),
    ...(live && bot.health === "ok" ? (["action.applyProfile"] as const) : []),
    ...(bot.state === "connected" || bot.state === "blocked"
      ? (["action.otherAccount"] as const)
      : []),
    "action.remove",
  ];
}

export function TelegramBotRow({
  row,
  view,
  disabledBecause,
  now,
  onDialog,
  onStatus,
}: {
  row: TargetRow;
  view: RowView;
  /** Why a Connect cannot be pressed, shown under it. */
  disabledBecause: ReactNode;
  now: number;
  onDialog: (dialog: TelegramRowDialogState) => void;
  onStatus?: (message: string) => void;
}) {
  const { t, locale } = useI18n();
  const strings = t.telegramBots;
  const { target, name, bot } = row;
  const { connects } = useTelegramPageState();
  const { providerName, supportURL } = useBranding();
  const refresh = useRefreshTelegramBots();
  const failure = useTelegramFailure();
  const connect = useTelegramConnect(bot, (error) => failure.show(error, name));
  const [busy, setBusy] = useState(false);
  const blockedId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const menu = useRef<HTMLButtonElement>(null);
  const focusRenewedLink = useRef(false);
  const setRenewedLink = useCallback((link: HTMLAnchorElement | null) => {
    if (!link || !focusRenewedLink.current) return;
    focusRenewedLink.current = false;
    link.focus();
  }, []);

  const liveConnect = liveConnectOf(
    bot ? connects.get(bot.id) : undefined,
    bot,
    now,
  );

  const run = async (key: TelegramKey, opener?: HTMLElement) => {
    if (key === "action.connect") {
      if (target) openTelegramSetup(target, opener);
      return;
    }
    if (!bot) {
      return;
    }
    if (key === "action.newLink") {
      if (busy) return;
      opener?.focus({ preventScroll: true });
      focusRenewedLink.current = true;
    }
    const dialogs: Partial<Record<TelegramKey, TelegramRowDialogState>> = {
      "action.pasteToken": { kind: "token", bot, name },
      "action.otherAccount": { kind: "otherAccount", bot, name },
      "action.remove": { kind: "remove", bot, name },
      "action.thatWasMe": { kind: "thatWasMe", bot, name },
      "action.useHere": { kind: "useHere", bot, name },
    };
    const dialog = dialogs[key];
    if (dialog) {
      onDialog(dialog);
      return;
    }
    setBusy(true);
    try {
      if (key === "action.reconnect" || key === "action.openChat") {
        await connect.request({ open: true });
      } else if (key === "action.newLink") {
        if (!(await connect.request({ open: false }))) {
          focusRenewedLink.current = false;
        }
      } else if (key === "action.tryNow") {
        await retryTelegramBot(bot.id);
        await refresh();
      } else if (key === "action.applyProfile") {
        await applyTelegramProfile(bot.id);
        if (onStatus) onStatus(strings.toast.profileApplied);
        else toast.success(strings.toast.profileApplied);
        await refresh();
      }
    } catch (error) {
      if (key === "action.newLink") focusRenewedLink.current = false;
      failure.show(error, name);
    } finally {
      setBusy(false);
    }
  };

  const linkOf = (key: TelegramKey): string | null => {
    if (key === "action.open" && bot) {
      return bot.url;
    }
    if (key === "action.openChat" && bot) {
      return bot.bind_mode === "creator" ? bot.url : (liveConnect?.url ?? null);
    }
    return null;
  };

  const label = (key: TelegramKey) => telegramText(strings, key, { name });
  const lastMessage = bot?.last_update_at ? new Date(bot.last_update_at) : null;
  const messageTime =
    lastMessage && !Number.isNaN(lastMessage.getTime())
      ? new Intl.DateTimeFormat(locale, {
          hour: "numeric",
          minute: "2-digit",
        }).format(lastMessage)
      : null;
  const lastUsed =
    lastMessage && messageTime
      ? lastMessage.toDateString() === new Date(now).toDateString()
        ? strings.row.lastToday({ time: messageTime })
        : strings.row.lastUsed({
            date: new Intl.DateTimeFormat(locale, {
              month: "short",
              day: "numeric",
            }).format(lastMessage),
            time: messageTime,
          })
      : strings.row.neverUsed;

  return (
    <li
      data-theme-part="card"
      className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-start gap-3 rounded-lg border p-3 [overflow-wrap:anywhere] min-[1024px]:grid-cols-[auto_minmax(0,1fr)_auto]"
      data-telegram-row={view.row}
      data-telegram-target={target ? telegramTargetOf(target) : undefined}
      tabIndex={-1}
    >
      {target ? <BotPicture target={target} /> : null}
      <div className="col-start-2 min-w-0 space-y-1">
        <div className="font-medium break-words">{name}</div>
        {Array.from(name).length > NAME_MAX ? (
          <p className="text-muted-foreground text-xs">
            {strings.profile.nameCut({ shortened: displayNameOf(name) })}
          </p>
        ) : null}
        {target?.kind === "custom_agent" ? (
          <p className="text-muted-foreground text-xs">
            {strings.kind.custom_agent}
          </p>
        ) : null}
        {row.instance ? <InstanceKind instance={row.instance} /> : null}
        {bot ? (
          <p className="text-muted-foreground text-xs">@{bot.bot_username}</p>
        ) : null}
        {view.lines.map((line) => (
          <p key={line.key} className="text-sm">
            {telegramText(strings, line.key, line.values)}
          </p>
        ))}
        {view.execution ? (
          <TelegramExecutionNotice reason={view.execution.reason} name={name} />
        ) : null}
        {view.row === 13 && view.lines[0]?.values.admin ? (
          <ProviderSupportLink
            provider={providerName}
            supportURL={supportURL}
          />
        ) : null}
        {bot?.state === "connected" ? (
          <p className="text-muted-foreground text-xs">{lastUsed}</p>
        ) : null}
        {disabledBecause && !bot ? (
          <div id={blockedId} className="text-muted-foreground text-xs">
            {disabledBecause}
          </div>
        ) : null}
      </div>
      <div className="col-span-2 flex max-w-full flex-wrap items-center gap-2 min-[1024px]:col-span-1 min-[1024px]:justify-end">
        {view.buttons.map((key) => {
          const href = linkOf(key);
          const renew = key === "action.newLink";
          return href ? (
            <Button
              key={key}
              asChild
              size="sm"
              variant={key === "action.openChat" ? "default" : "outline"}
              className={`${WRAPS} flex-1 min-[1024px]:flex-none`}
            >
              <a
                ref={key === "action.openChat" ? setRenewedLink : undefined}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                data-telegram-open={key === "action.open" ? "" : undefined}
              >
                {label(key)}
                <ExternalLinkIcon aria-hidden />
              </a>
            </Button>
          ) : (
            <Button
              key={key}
              type="button"
              size="sm"
              variant={key === "action.openChat" ? "default" : "outline"}
              className={cn(
                WRAPS,
                "flex-1 min-[1024px]:flex-none",
                renew &&
                  busy &&
                  "bg-muted text-muted-foreground pointer-events-none",
              )}
              disabled={
                (!renew && busy) ||
                (key === "action.connect" && !!disabledBecause)
              }
              aria-disabled={renew && busy ? true : undefined}
              aria-describedby={
                key === "action.connect" && disabledBecause
                  ? blockedId
                  : undefined
              }
              data-telegram-connect={key === "action.connect" ? "" : undefined}
              onBlur={
                renew
                  ? (event) => {
                      if (event.relatedTarget) focusRenewedLink.current = false;
                    }
                  : undefined
              }
              onClick={(event) => void run(key, event.currentTarget)}
            >
              {label(key)}
            </Button>
          );
        })}
        {bot ? (
          <>
            <Button
              ref={menu}
              type="button"
              size="icon-sm"
              variant="outline"
              aria-label={strings.row.menu({ name })}
              onClick={() => setMenuOpen(true)}
            >
              <EllipsisIcon className="size-4" aria-hidden />
            </Button>
            {menuOpen && (
              <Dialog
                open
                onOpenChange={(open) => {
                  if (!open) setMenuOpen(false);
                }}
              >
                <DialogContent returnFocus={menu} aria-describedby={undefined}>
                  <DialogHeader>
                    <DialogTitle>{strings.row.menuTitle({ name })}</DialogTitle>
                  </DialogHeader>
                  <div className="grid gap-1">
                    {menuOf(bot, view.row).map((key) => {
                      const Icon = menuIcons[key];
                      const remove = key === "action.remove";
                      return (
                        <Button
                          key={key}
                          type="button"
                          variant="ghost"
                          className={`justify-start text-left whitespace-normal ${remove ? "text-destructive hover:text-destructive mt-2 rounded-t-none border-t" : ""}`}
                          onClick={() => {
                            setMenuOpen(false);
                            void run(key);
                          }}
                        >
                          <Icon aria-hidden />
                          {label(key)}
                        </Button>
                      );
                    })}
                  </div>
                </DialogContent>
              </Dialog>
            )}
          </>
        ) : null}
      </div>
    </li>
  );
}

function InstanceKind({ instance }: { instance: SynthView }) {
  const { t } = useI18n();
  const copy = t.telegramBots.kind;
  const owner = usePersonName(
    instance.access === "owner" ? "" : (instance.owner_id ?? ""),
  );
  return (
    <p className="text-muted-foreground text-xs">
      {instance.access === "owner"
        ? copy.synth
        : instance.owner_id === null
          ? copy.synthOwnerless
          : copy.synthOwned({ owner: owner ?? "…" })}
    </p>
  );
}
export function TelegramExecutionNotice({
  reason,
  name,
}: {
  reason: ExecutionReason | null;
  name?: string;
}) {
  const reader = useTelegramReader();
  const branding = useBranding();
  const storage = useStorage();
  return (
    <ExecutionNotice
      area="agent"
      reason={reason}
      name={name}
      administrator={reader.admin}
      provider={branding.providerName}
      supportURL={branding.supportURL}
      storageReason={storage.reason}
    />
  );
}
