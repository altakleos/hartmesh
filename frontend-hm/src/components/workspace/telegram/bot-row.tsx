"use client";

import {
  CheckIcon,
  ExternalLinkIcon,
  MessageSquareIcon,
  PencilIcon,
  TrashIcon,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ExecutionNotice,
  ProviderSupportLink,
} from "@/components/workspace/instances/execution-notice";
import { usePersonName } from "@/components/workspace/person-name";
import { synthURL } from "@/core/agent-instances/addresses";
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
  lineWarns,
  liveConnectOf,
  type RowView,
  type TargetRow,
} from "@/core/telegram-bots/rows";
import { type TelegramKey, telegramText } from "@/core/telegram-bots/text";
import { displayNameOf } from "@/core/telegram-bots/username";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";
import { cn } from "@/lib/utils";

import { LowRow, type LowRowLink } from "../settings/low-row";

import { BotPicture } from "./bot-picture";
import { BELOW_TITLE, type TelegramRowDialogState } from "./row-dialogs";
import { openTelegramSetup, useTelegramPageState } from "./setup-dialog-store";
import { useTelegramConnect, useTelegramFailure } from "./use-telegram-failure";
import { WRAPS } from "./wraps";

const NAME_MAX = 64;
const MENU_HIDDEN_ROWS = new Set([1, 5]);
/** States of a few words; every other sentence stands whole under the row. */
const BESIDE = new Set<TelegramKey>([
  "state.connected",
  "state.none",
  "state.preparing",
  "state.sectionPaused",
]);
const menuIcons = {
  "action.pasteToken": PencilIcon,
  "action.applyProfile": CheckIcon,
  "action.otherAccount": MessageSquareIcon,
  "action.remove": TrashIcon,
};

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
  held = false,
  now,
  onDialog,
  onStatus,
}: {
  row: TargetRow;
  view: RowView;
  /** Why nothing can be connected, shown under the row in place of Connect. */
  disabledBecause: ReactNode;
  /** Connect keeps its place while it is not yet known whether it may be used. */
  held?: boolean;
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
  const [menuOpen, setMenuOpen] = useState(false);
  const menu = useRef<HTMLButtonElement | null>(null);
  const focusRenewedLink = useRef(false);
  const setRenewedLink = useCallback((link: HTMLAnchorElement | null) => {
    if (!link || !focusRenewedLink.current) return;
    focusRenewedLink.current = false;
    link.focus();
  }, []);

  // A synth read late can take Connect away; the focus then stays on its row.
  const item = useRef<HTMLLIElement>(null);
  const connectLink = useCallback((button: HTMLButtonElement | null) => {
    if (!button) return;
    return () => {
      if (document.activeElement === button)
        queueMicrotask(() => item.current?.focus({ preventScroll: true }));
    };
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

  const separator = locale === "zh-CN" ? "：" : ": ";
  const menuTitle = strings.row.menuTitle({ name });
  const links: LowRowLink[] = [];
  if (bot && view.buttons.includes("action.open"))
    links.push({
      id: "open",
      label: strings.row.open,
      spoken: label("action.open") + separator + name,
      href: bot.url,
      marks: { "data-telegram-open": "" },
    });
  if (bot)
    links.push({
      id: "change",
      label: strings.row.change,
      spoken: strings.row.change + separator + menuTitle,
      onClick: (button) => {
        menu.current = button;
        setMenuOpen(true);
      },
    });
  else if (!disabledBecause)
    links.push({
      id: "connect",
      label: strings.row.connect,
      spoken: label("action.connect") + separator + name,
      held,
      onClick: (button) => void run("action.connect", button),
      marks: { "data-telegram-connect": "" },
      buttonRef: connectLink,
    });

  const kind = row.instance ? (
    <InstanceKind instance={row.instance} />
  ) : target?.kind === "custom_agent" ? (
    strings.kind.custom_agent
  ) : null;
  const beside = view.lines.find(({ key }) => BESIDE.has(key));
  const sentences = view.lines.filter((line) => line !== beside);
  const buttons = view.buttons.filter(
    (key) => key !== "action.open" && key !== "action.connect",
  );
  const nameCut = Array.from(name).length > NAME_MAX;
  const blocked = bot ? null : disabledBecause;

  return (
    <>
      <LowRow
        ref={item}
        name={name}
        picture={target ? <BotPicture target={target} /> : undefined}
        state={
          beside && (bot || !kind)
            ? telegramText(strings, beside.key, beside.values)
            : kind
        }
        links={links}
        linkSubject={name}
        data-telegram-row={view.row}
        data-telegram-target={target ? telegramTargetOf(target) : undefined}
        tabIndex={-1}
      >
        {nameCut || sentences.length || buttons.length || blocked ? (
          <>
            {sentences.map((line) => (
              <p
                key={line.key}
                className={
                  lineWarns(view.row, line.key) ? "text-warn" : undefined
                }
              >
                {telegramText(strings, line.key, line.values)}
              </p>
            ))}
            {view.execution ? (
              <TelegramExecutionNotice
                reason={view.execution.reason}
                name={name}
              />
            ) : null}
            {view.row === 13 && view.lines[0]?.values.admin ? (
              <ProviderSupportLink
                provider={providerName}
                supportURL={supportURL}
              />
            ) : null}
            {blocked ? <div>{blocked}</div> : null}
            {nameCut ? (
              <p className="text-muted-foreground text-xs">
                {strings.profile.nameCut({ shortened: displayNameOf(name) })}
              </p>
            ) : null}
            {buttons.length ? (
              <div className="flex flex-wrap gap-2 pt-1">
                {buttons.map((key) => {
                  if (key === "action.changePolicy")
                    return target?.kind === "agent" ? (
                      <Button
                        key={key}
                        asChild
                        size="sm"
                        variant="outline"
                        className={WRAPS}
                      >
                        <Link
                          href={synthURL(target.id, {
                            tab: "settings",
                            section: "telegram",
                          })}
                        >
                          {label(key)}
                        </Link>
                      </Button>
                    ) : null;
                  const href = linkOf(key);
                  const renew = key === "action.newLink";
                  return href ? (
                    <Button key={key} asChild size="sm" className={WRAPS}>
                      <a
                        ref={setRenewedLink}
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer"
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
                      variant={
                        key === "action.openChat" ? "default" : "outline"
                      }
                      className={cn(
                        WRAPS,
                        renew &&
                          busy &&
                          "bg-muted text-muted-foreground pointer-events-none",
                      )}
                      disabled={!renew && busy}
                      aria-disabled={renew && busy ? true : undefined}
                      onBlur={
                        renew
                          ? (event) => {
                              if (event.relatedTarget)
                                focusRenewedLink.current = false;
                            }
                          : undefined
                      }
                      onClick={(event) => void run(key, event.currentTarget)}
                    >
                      {label(key)}
                    </Button>
                  );
                })}
              </div>
            ) : null}
          </>
        ) : null}
      </LowRow>
      {bot && menuOpen ? (
        <Dialog open onOpenChange={setMenuOpen}>
          <DialogContent returnFocus={menu} className={BELOW_TITLE}>
            <DialogHeader>
              <DialogTitle className="line-clamp-2">{menuTitle}</DialogTitle>
            </DialogHeader>
            <DialogDescription>
              @{bot.bot_username}
              {bot.state === "connected" ? ` · ${lastUsed}` : null}
            </DialogDescription>
            <div className="grid gap-1">
              {menuOf(bot, view.row).map((key) => {
                const Icon = menuIcons[key];
                const remove = key === "action.remove";
                return (
                  <Button
                    key={key}
                    type="button"
                    variant="ghost"
                    className={`${WRAPS} justify-start text-left ${remove ? "text-destructive hover:text-destructive mt-2 rounded-t-none border-t" : ""}`}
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
      ) : null}
    </>
  );
}

function InstanceKind({ instance }: { instance: SynthView }) {
  const { t } = useI18n();
  const copy = t.telegramBots.kind;
  const owner = usePersonName(
    instance.access === "owner" ? "" : (instance.owner_id ?? ""),
  );
  return (
    <>
      {instance.access === "owner"
        ? copy.synth
        : instance.owner_id === null
          ? copy.synthOwnerless
          : copy.synthOwned({ owner: owner ?? "…" })}
    </>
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
