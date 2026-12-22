"use client";

import { useQueryClient } from "@tanstack/react-query";
import { CheckIcon, ExternalLinkIcon, TriangleAlertIcon } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import {
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAgents } from "@/core/agents/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import type { ExecutionReason } from "@/core/features/api";
import { useAgentInstances, useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import {
  addTelegramBot,
  type Bot,
  type Connect,
  TELEGRAM_SECTION_REFUSALS,
  TelegramRefusal,
  telegramRefusalKey,
} from "@/core/telegram-bots/api";
import {
  useRefreshTelegramBots,
  useTelegramBots,
  useTelegramClock,
  useTelegramReader,
} from "@/core/telegram-bots/hooks";
import {
  useTelegramInstanceDetail,
  useTelegramInstanceDiscovery,
} from "@/core/telegram-bots/instance-hooks";
import {
  instanceConnectBlock,
  type InstanceConnectBlock,
} from "@/core/telegram-bots/instance-state";
import { MESSAGE_SETTINGS_SHOWN } from "@/core/telegram-bots/rows";
import {
  liveConnectOf,
  rowOf,
  type RowView,
  type TargetRow,
  sectionNoticeOf,
  setupStageOf,
  stopsSetup,
  targetRowsOf,
} from "@/core/telegram-bots/rows";
import { telegramText, type TelegramKey } from "@/core/telegram-bots/text";
import { displayNameOf, suggestUsername } from "@/core/telegram-bots/username";
import {
  type AgentTarget,
  serverTargetOf,
  telegramTargetOf,
  webPageHref,
} from "@/core/telegram-bots/web-pages";
import { useIsMobile } from "@/hooks/use-mobile";

import { openSettingsDialog } from "../settings/settings-dialog-store";

import { TelegramExecutionNotice } from "./bot-row";
import { TelegramConnectNotice } from "./instance-controls";
import { TelegramQrCode } from "./qr-code";
import { timeZonesWith } from "./settings-block";
import {
  closeTelegramSetup,
  holdTelegramConnect,
  openTelegramSetup,
  rememberTelegramSetup,
  telegramSetupAfterBotFather,
  requestTelegramSettingsFocus,
  telegramConnectEpoch,
  useTelegramPageState,
} from "./setup-dialog-store";
import { TelegramTokenField, useWebhookConsent } from "./token-dialog";
import {
  refusalOther,
  useTelegramConnect,
  useTelegramDisconnect,
  useTelegramFailure,
  useTelegramValues,
} from "./use-telegram-failure";

const BOT_FATHER = "https://t.me/BotFather";
const WAIT_POLL_MS = 2000;
const HINT_AFTER_MS = 60_000;
/** A button holds its words on one line, and a name can be long enough to leave the dialog. */
const WRAPS = "h-auto max-w-full whitespace-normal";

function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
}

function botOf(bots: Bot[] | undefined, target: AgentTarget): Bot | null {
  const { agent_kind, agent_ref } = serverTargetOf(target);
  return (
    bots?.find(
      (bot) => bot.agent_kind === agent_kind && bot.agent_ref === agent_ref,
    ) ?? null
  );
}

interface DialogRefusal {
  key: TelegramKey;
  reason: string | null;
  other: string;
  linkId: string | null;
  execution?: { reason: ExecutionReason | null };
}

function BeforeDetails() {
  const { t } = useI18n();
  const { voice, voiceProvider } = useTelegram();
  const { before } = t.telegramBots.setup;
  return (
    <>
      <ul className="list-outside list-disc space-y-2 pl-5 text-sm">
        {before.points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
      {voice === "available" && voiceProvider && (
        <p className="text-sm">
          {before.voice({
            transcriber: t.telegramBots.transcriber[voiceProvider],
          })}
        </p>
      )}
    </>
  );
}

function StageAction({
  footer,
  children,
}: {
  footer: HTMLElement | null;
  children: ReactNode;
}) {
  return footer ? createPortal(children, footer) : null;
}

function StepHeading({ number, title }: { number?: number; title: string }) {
  const { t } = useI18n();
  return (
    <div className="space-y-1">
      {number && (
        <p className="text-muted-foreground text-xs">
          {t.telegramBots.setup.step({ number })}
        </p>
      )}
      <h3
        className="font-semibold focus:outline-none"
        data-telegram-step-title
        tabIndex={-1}
      >
        {title}
      </h3>
    </div>
  );
}

function StepOne({
  target,
  name,
  footer,
  onPaste,
  onBotFather,
  onCopied,
  phoneLink,
  extra,
  hasBot,
}: {
  target: AgentTarget;
  name: string;
  footer: HTMLElement | null;
  onPaste: () => void;
  onBotFather: () => void;
  onCopied: (username: string) => void;
  phoneLink: string;
  extra: ReactNode;
  hasBot: boolean;
}) {
  const { t } = useI18n();
  const setup = t.telegramBots.setup;
  const strings = setup.step1;
  const [username, setUsername] = useState(() => suggestUsername(target));
  const [copied, setCopied] = useState(false);
  const [phoneCode, setPhoneCode] = useState(false);
  const [beforeDetails, setBeforeDetails] = useState(false);
  const mobile = useIsMobile();

  async function openBotFather() {
    // The external tab opens while the browser still recognizes this press.
    const copying = writeTextToClipboard(username);
    onBotFather();
    window.open(BOT_FATHER, "_blank", "noopener,noreferrer");
    if (await copying) onCopied(username);
  }

  return (
    <section className="space-y-3">
      <StepHeading number={1} title={strings.title} />
      <p className="text-sm">{strings.intro}</p>
      <ol className="list-outside list-decimal space-y-2 pl-5 text-sm">
        <li>{strings.a}</li>
        <li>{strings.b({ botName: displayNameOf(name) })}</li>
        <li>
          {strings.c({ username: "" })}
          <div className="mt-1 space-y-1">
            <code className="block font-mono [overflow-wrap:anywhere]">
              {username}
            </code>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                className={WRAPS}
                onClick={() =>
                  void writeTextToClipboard(username).then(setCopied)
                }
              >
                {copied ? strings.copiedMark : strings.copyAgain}
              </Button>
              <Button
                type="button"
                variant="outline"
                className={WRAPS}
                onClick={() => {
                  setCopied(false);
                  setUsername(suggestUsername(target));
                }}
              >
                {strings.another}
              </Button>
            </div>
          </div>
        </li>
        <li>{strings.d}</li>
      </ol>
      <p className="text-muted-foreground text-xs">{strings.public}</p>
      <details className="text-sm">
        <summary className="control-target flex cursor-pointer items-center">
          {strings.helpTitle}
        </summary>
        <ul className="mt-1 list-inside list-disc space-y-1">
          <li>{strings.helpTaken}</li>
          <li>{strings.helpTooMany}</li>
          <li>{strings.helpCopy}</li>
        </ul>
      </details>
      {hasBot && (
        <div className="space-y-2 text-sm">
          <p>
            {setup.before.again}{" "}
            <Button
              type="button"
              variant="link"
              className="h-auto p-0"
              aria-expanded={beforeDetails}
              onClick={() => setBeforeDetails((open) => !open)}
            >
              {setup.before.show}
            </Button>
          </p>
          {beforeDetails && (
            <>
              <BeforeDetails />
              {extra}
            </>
          )}
        </div>
      )}
      {!mobile && (
        <div className="hidden space-y-2 md:block">
          <p className="text-muted-foreground text-sm">
            {setup.onPhone}{" "}
            <Button
              type="button"
              variant="link"
              className="h-auto p-0"
              onClick={() => setPhoneCode(true)}
            >
              {setup.onPhoneLink}
            </Button>
          </p>
          {phoneCode && (
            <TelegramQrCode value={phoneLink} label={setup.onPhoneQr} />
          )}
        </div>
      )}
      <Button
        type="button"
        variant="link"
        className="h-auto p-0"
        onClick={onPaste}
      >
        {strings.haveToken}
      </Button>
      <StageAction footer={footer}>
        <Button
          type="button"
          onClick={() => void openBotFather()}
          className={WRAPS}
        >
          {strings.open}
        </Button>
      </StageAction>
    </section>
  );
}

function StepTwo({
  target,
  name,
  needsZone,
  isFirst,
  onAdded,
  footer,
  onBack,
  copied,
}: {
  target: AgentTarget;
  name: string;
  needsZone: boolean;
  isFirst: boolean;
  onAdded: (first: boolean) => void;
  footer: HTMLElement | null;
  onBack: () => void;
  copied: string | null;
}) {
  const { t, locale } = useI18n();
  const strings = t.telegramBots;
  const refresh = useRefreshTelegramBots();
  const failure = useTelegramFailure();
  const values = useTelegramValues(name);
  const [zone, setZone] = useState("");
  const [askZone, setAskZone] = useState(needsZone);
  const [checking, setChecking] = useState(false);
  const [refusal, setRefusal] = useState<DialogRefusal | null>(null);
  const consent = useWebhookConsent();
  const capture = useSpaceActionSignal(telegramTargetOf(target));
  const queryClient = useQueryClient();

  const send = async (token: string) => {
    setChecking(true);
    setRefusal(null);
    const epoch = telegramConnectEpoch();
    const signal = capture();
    try {
      const answer = await addTelegramBot(
        {
          ...serverTargetOf(target),
          token,
          timezone: zone || browserTimeZone(),
          locale,
          ...(consent.covers(token) ? { take_over_webhook: true } : {}),
        },
        signal,
      );
      signal.throwIfAborted();
      holdTelegramConnect(answer.bot.id, answer.connect, epoch);
      onAdded(isFirst);
      await refresh();
    } catch (error) {
      if (signal.aborted) return;
      const reason = error instanceof TelegramRefusal ? error.reason : null;
      if (reason === "webhook-set") {
        consent.refuse(token);
      }
      if (reason === "timezone-required" || reason === "invalid-timezone") {
        setAskZone(true);
      }
      // The bot may exist even so, when only the answer was lost. The list moves
      // the dialog on, where pasting the token again would say to make another.
      await refresh();
      if (signal.aborted) return;
      if (
        target.kind === "agent" &&
        [
          "policy-off",
          "execution-unavailable",
          "agent-not-found",
          "unavailable",
          "ceiling",
        ].includes(reason ?? "")
      ) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["agent-instances"] }),
          queryClient.invalidateQueries({ queryKey: ["features"] }),
        ]);
        if (signal.aborted) return;
      }
      if (reason !== null && TELEGRAM_SECTION_REFUSALS.has(reason)) {
        failure.handled(error);
      }
      setRefusal({
        key:
          error instanceof TelegramRefusal
            ? telegramRefusalKey(error)
            : "refusal.failed",
        reason,
        other:
          error instanceof TelegramRefusal ? refusalOther(strings, error) : "",
        linkId:
          error instanceof TelegramRefusal ? (error.link_id ?? null) : null,
        ...(reason === "execution-unavailable" &&
        error instanceof TelegramRefusal
          ? { execution: { reason: error.execution_reason } }
          : {}),
      });
    } finally {
      if (!signal.aborted) setChecking(false);
    }
  };

  const { data } = useTelegramBots();
  const linked = data?.bots.find((bot) => bot.id === refusal?.linkId);

  const feedback = refusal ? (
    <div className="space-y-2" role="alert">
      {refusal.execution ? (
        <TelegramExecutionNotice
          reason={refusal.execution.reason}
          name={name}
        />
      ) : (
        <p className="text-destructive flex items-start gap-1.5 text-sm">
          <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
          {telegramText(strings, refusal.key, {
            ...values,
            other: refusal.other,
          })}
        </p>
      )}
      {refusal.reason === "webhook-set" ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            consent.agree();
            setRefusal(null);
          }}
        >
          {strings.action.useHere}
        </Button>
      ) : null}
      {linked ? (
        <Button asChild variant="outline" size="sm">
          <a href={linked.url} target="_blank" rel="noopener noreferrer">
            {strings.action.open}
          </a>
        </Button>
      ) : null}
    </div>
  ) : null;

  return (
    <section className="space-y-2">
      <StepHeading number={2} title={strings.setup.step2.title} />
      {copied && (
        <p className="text-muted-foreground text-sm" role="status">
          {strings.setup.step1.copied({ username: copied })}
        </p>
      )}
      {askZone ? (
        <div className="space-y-1">
          <p className="text-sm">{strings.setup.timezone.ask}</p>
          <div className="text-sm font-medium" id="telegram-setup-zone">
            {strings.setup.timezone.label}
          </div>
          <Select value={zone} onValueChange={setZone}>
            <SelectTrigger aria-labelledby="telegram-setup-zone">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {timeZonesWith("")
                .filter(Boolean)
                .map((item) => (
                  <SelectItem key={item} value={item}>
                    {item}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
        </div>
      ) : null}
      <TelegramTokenField
        disabled={checking || (askZone && !zone)}
        setupFooter={footer}
        checking={checking}
        refused={refusal !== null}
        feedback={feedback}
        onToken={(token) => void send(token)}
        onNoToken={() =>
          setRefusal({
            key: "refusal.format",
            reason: null,
            other: "",
            linkId: null,
          })
        }
      />
      <Button
        type="button"
        variant="link"
        className="h-auto p-0"
        onClick={onBack}
      >
        {strings.setup.step2.back}
      </Button>
      <p
        aria-live="polite"
        className={
          consent.agreed && !checking && !refusal
            ? "text-muted-foreground text-sm"
            : "sr-only"
        }
      >
        {consent.agreed && !checking && !refusal
          ? strings.token.pasteOnceMore
          : null}
      </p>
    </section>
  );
}

function StepThree({
  bot,
  name,
  connect,
  expired,
  footer,
  focusRenewedLink,
}: {
  bot: Bot;
  name: string;
  connect: Connect | undefined;
  expired: boolean;
  footer: HTMLElement | null;
  focusRenewedLink: RefObject<boolean>;
}) {
  const { t } = useI18n();
  const strings = t.telegramBots;
  const failure = useTelegramFailure();
  const values = useTelegramValues(name);
  const [hint, setHint] = useState(false);
  const mobile = useIsMobile();
  const [line, setLine] = useState<TelegramKey | null>(null);
  const fresh = useTelegramConnect(bot, (error) => {
    focusRenewedLink.current = false;
    const refusal = error instanceof TelegramRefusal ? error : null;
    setLine(refusal ? telegramRefusalKey(refusal) : "refusal.failed");
    if (refusal?.reason && TELEGRAM_SECTION_REFUSALS.has(refusal.reason)) {
      failure.handled(refusal);
    }
  });

  useEffect(() => {
    const timer = setTimeout(() => setHint(true), HINT_AFTER_MS);
    return () => clearTimeout(timer);
  }, []);

  const request = (open: boolean) => {
    setLine(null);
    if (expired) focusRenewedLink.current = true;
    void fresh.request({ open });
  };

  return (
    <section className="space-y-2">
      <StepHeading number={3} title={strings.setup.step3.title} />
      <p className="text-sm">
        {strings.setup.step3.chatIntro({ username: bot.bot_username })}
      </p>
      {expired && (
        <p className="bg-warn-bg text-warn flex items-start gap-2 rounded-lg p-3 text-sm">
          <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
          {strings.setup.step3.expired}
        </p>
      )}
      {connect && !expired && !mobile && (
        <div className="hidden md:block">
          <TelegramQrCode value={connect.url} label={strings.setup.step3.qr} />
        </div>
      )}
      <StageAction footer={footer}>
        {expired ? (
          <Button
            type="button"
            disabled={fresh.busy}
            onClick={() => request(false)}
          >
            {strings.action.newLink}
          </Button>
        ) : connect ? (
          <Button asChild className={WRAPS}>
            <a
              href={connect.url}
              target="_blank"
              rel="noopener noreferrer"
              data-telegram-open-chat
            >
              {strings.action.openChat}
              <ExternalLinkIcon aria-hidden />
            </a>
          </Button>
        ) : (
          <Button
            type="button"
            className={WRAPS}
            disabled={fresh.busy}
            onClick={() => request(true)}
          >
            {strings.action.openChat}
          </Button>
        )}
      </StageAction>
      {expired ? null : (
        <p className="flex items-center gap-2 text-sm" aria-live="polite">
          <span
            className="bg-primary/45 size-2 shrink-0 rounded-full"
            aria-hidden
          />
          {strings.setup.step3.waiting}
        </p>
      )}
      {!expired && hint ? (
        <p className="text-muted-foreground text-sm">
          {strings.setup.step3.hint}
        </p>
      ) : null}
      {line ? (
        <p className="text-destructive text-sm" role="alert">
          {telegramText(strings, line, values)}
        </p>
      ) : null}
    </section>
  );
}

/** A bot that cannot hear Start: what its row says, and the way to the row's buttons. */
function SetupFault({ view, target }: { view: RowView; target: AgentTarget }) {
  const { t } = useI18n();
  const strings = t.telegramBots;
  const router = useRouter();
  const pathname = usePathname();
  const feature = useTelegram();
  // The row's one word; the reason stands in the section's notice.
  const notice = view.row === 1 ? sectionNoticeOf(feature, true) : null;
  const lines = notice ? [{ ...view.lines[0]!, key: notice.key }] : view.lines;
  const href = webPageHref("telegram", target, pathname);
  return (
    <section className="space-y-2">
      <p className="text-sm">{strings.setup.fault}</p>
      {lines.map((line) => (
        <p key={line.key} className="text-sm">
          {telegramText(strings, line.key, line.values)}
        </p>
      ))}
      {view.execution ? (
        <TelegramExecutionNotice
          reason={view.execution.reason}
          name={target.kind === "chat" ? undefined : target.name}
        />
      ) : null}
      <Button
        type="button"
        onClick={() => {
          closeTelegramSetup(() => {
            if (href) router.push(href);
          });
        }}
      >
        {strings.webPage.telegram}
      </Button>
    </section>
  );
}

/** Read candidate details in row order; an unreadable candidate never becomes a Connect. */
function NextTarget({ rows }: { rows: TargetRow[] }) {
  const row = rows[0];
  const detail = useTelegramInstanceDetail(row?.instance);
  const feature = useAgentInstances();
  const telegram = useTelegram();
  const { user } = useAuth();
  const { data } = useTelegramBots();
  const { t } = useI18n();
  if (!row?.target) return null;
  if (row.target.kind === "agent" && detail.isPending) return null;
  if (
    row.target.kind === "agent" &&
    (detail.isError ||
      !detail.data ||
      instanceConnectBlock({
        instance: detail.data,
        feature,
        telegram,
        bots: data,
        canRead: !!user && hasCeiling(user.permissions, "agents:read"),
      }))
  )
    return (
      <NextTarget
        key={telegramTargetOf(rows[1]?.target ?? { kind: "chat" })}
        rows={rows.slice(1)}
      />
    );
  const target =
    row.target.kind === "agent" && detail.data
      ? {
          kind: "agent" as const,
          id: detail.data.id,
          name: detail.data.name,
          access: detail.data.access,
        }
      : row.target;
  return (
    <a
      href={`?settings=channels&telegram=${encodeURIComponent(telegramTargetOf(target))}&telegram_setup=1`}
      className="control-target text-primary inline-flex items-center underline"
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
          return;
        event.preventDefault();
        openTelegramSetup(target);
      }}
    >
      {t.telegramBots.setup.done.next({
        nextName: target.kind === "chat" ? row.name : target.name,
      })}
    </a>
  );
}

function DoneScreen({
  bot,
  name,
  firstBot,
  footer,
}: {
  bot: Bot;
  name: string;
  firstBot: boolean;
  footer: HTMLElement | null;
}) {
  const { t } = useI18n();
  const strings = t.telegramBots;
  const feature = useTelegram();
  const { data } = useTelegramBots();
  const { agents } = useAgents();
  const leaving = useTelegramDisconnect();
  const discovery = useTelegramInstanceDiscovery();

  const settings = data?.settings;
  const blocked =
    sectionNoticeOf(feature, true) !== null ||
    (data !== undefined && data.limits.used >= data.limits.per_person);
  const next =
    blocked || discovery.pending || discovery.error
      ? []
      : targetRowsOf({
          chatName: strings.chatName,
          agentNames: agents.map((agent) => agent.name),
          bots: data?.bots ?? [],
          instances: discovery.instances,
        }).filter((row) => row.bot === null);

  const language = settings?.locale === "zh-CN" ? "中文" : "English";

  return (
    <section className="space-y-3">
      <p className="bg-ok-bg text-ok flex items-start gap-2 rounded-lg p-3 text-sm">
        <CheckIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
        {strings.setup.done.body({ telegramName: bot.connected_as ?? "" })}
      </p>
      <p className="text-muted-foreground text-sm">
        {strings.setup.done.notYou}{" "}
        <Button
          type="button"
          variant="link"
          className="h-auto p-0"
          disabled={leaving.busy}
          onClick={() => void leaving.disconnect(bot, name)}
        >
          {strings.action.disconnect}
        </Button>
      </p>
      {settings ? (
        <p className="text-sm">
          {strings.setup.done.locale({
            language,
            timezone: settings.timezone,
          })}{" "}
          <Button
            type="button"
            variant="link"
            className="h-auto p-0"
            onClick={() => {
              closeTelegramSetup(() => {
                requestTelegramSettingsFocus();
                openSettingsDialog("channels");
              });
            }}
          >
            {strings.setup.done.change}
          </Button>
        </p>
      ) : null}
      {firstBot &&
      settings &&
      MESSAGE_SETTINGS_SHOWN &&
      settings.quiet_enabled ? (
        <p className="text-muted-foreground text-sm">
          {strings.setup.done.quiet({
            start: settings.quiet_start,
            end: settings.quiet_end,
          })}
        </p>
      ) : null}
      {bot.profile_synced ? null : (
        <p className="text-muted-foreground text-sm">
          {strings.setup.done.profileLater}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <NextTarget
          key={next[0]?.target ? telegramTargetOf(next[0].target) : "none"}
          rows={next}
        />
        <StageAction footer={footer}>
          <div className="flex flex-col gap-2">
            <Button asChild className={WRAPS}>
              <a href={bot.url} target="_blank" rel="noopener noreferrer">
                {strings.action.openChat}
                <ExternalLinkIcon aria-hidden />
              </a>
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => closeTelegramSetup()}
            >
              {strings.setup.done.close}
            </Button>
          </div>
        </StageAction>
      </div>
    </section>
  );
}

export function TelegramSetupDialog({ target }: { target: AgentTarget }) {
  const { t } = useI18n();
  const strings = t.telegramBots;
  const feature = useTelegram();
  const agentsFeature = useAgentInstances();
  const { user } = useAuth();
  const detail = useTelegramInstanceDetail(
    target.kind === "agent"
      ? { id: target.id, access: target.access }
      : undefined,
  );
  const reader = useTelegramReader();
  const { connects, opener } = useTelegramPageState();
  const returnFocus = useRef<HTMLElement | null>(opener);
  const focusRenewedLink = useRef(false);
  const account = user?.id ?? "";
  const [firstBot, setFirstBot] = useState(false);
  const [continueSetup, setContinueSetup] = useState(false);
  const [pasteStep, setPasteStep] = useState(() =>
    telegramSetupAfterBotFather(account, target),
  );
  const [copied, setCopied] = useState<string | null>(null);
  const [footer, setFooter] = useState<HTMLDivElement | null>(null);
  const content = useRef<HTMLDivElement>(null);
  const { data, isPending, isError } = useTelegramBots({
    refetchInterval: (query) => {
      const seen = botOf(query.state.data?.bots, target);
      const stage = setupStageOf(seen, Date.now());
      // An expired link waits for nothing, unless the fault it hides can clear.
      return stage === "waiting" ||
        (stage === "expired" && seen?.health !== "ok")
        ? WAIT_POLL_MS
        : false;
    },
  });

  const name =
    target.kind === "chat"
      ? strings.chatName
      : (detail.data?.name ?? target.name);
  const now = useTelegramClock();
  const bot = botOf(data?.bots, target);
  const stage = setupStageOf(bot, now);
  const execution =
    agentsFeature.execution === "unavailable"
      ? { execution: "unavailable" as const, reason: agentsFeature.reason }
      : detail.data?.execution;
  const view = bot
    ? rowOf({
        name,
        bot,
        feature,
        reader,
        now,
        instance: target.kind === "agent" ? detail.data : undefined,
        execution,
      })
    : null;
  const canRead = !!user && hasCeiling(user.permissions, "agents:read");
  const block: InstanceConnectBlock | null =
    target.kind !== "agent"
      ? null
      : !canRead
        ? { kind: "ceiling" }
        : detail.isError
          ? { kind: "unreadable" }
          : detail.isPending
            ? { kind: "loading" }
            : detail.data
              ? instanceConnectBlock({
                  instance: detail.data,
                  feature: agentsFeature,
                  telegram: feature,
                  bots: data,
                  canRead,
                })
              : { kind: "use" };
  const unread =
    target.kind === "agent" && (!canRead || detail.isPending || detail.isError);
  const blocking = unread || (!bot && block);
  const explanation =
    block && detail.data ? (
      <TelegramConnectNotice block={block} instance={detail.data} />
    ) : block?.kind === "loading" ? (
      t.common.loading
    ) : block?.kind === "unreadable" ? (
      strings.unavailable.loadError
    ) : block?.kind === "ceiling" ? (
      strings.refusal.ceiling
    ) : (
      strings.refusal.agentGone({ name })
    );
  const connect = liveConnectOf(
    bot ? connects.get(bot.id) : undefined,
    bot,
    now,
  );
  const ownAddress = useMemo(
    () =>
      typeof window === "undefined"
        ? ""
        : `${window.location.origin}/workspace?settings=channels&telegram=${telegramTargetOf(target)}`,
    [target],
  );

  const step =
    isPending ||
    (isError && !data) ||
    blocking ||
    (bot && view && stopsSetup(view.row))
      ? "status"
      : stage !== "steps"
        ? stage
        : pasteStep
          ? "paste"
          : !continueSetup && data?.bots.length === 0
            ? "before"
            : "create";

  const announcement = {
    before: strings.setup.before.title,
    create: strings.setup.step1.title,
    paste: strings.setup.step2.title,
    waiting: strings.setup.step3.title,
    expired: strings.setup.step3.title,
    done: strings.setup.done.title({ name }),
    status: "",
  }[step];

  useEffect(() => {
    if (stage === "done") rememberTelegramSetup(account, target, false);
  }, [account, stage, target]);

  const lastStep = useRef(step);
  lastStep.current = step;
  useLayoutEffect(() => {
    const container = content.current;
    if (!container) return;
    container.scrollTop = 0;
    container
      .closest('[data-slot="dialog-content"]')
      ?.querySelector<HTMLElement>("[data-telegram-step-title]")
      ?.focus({ preventScroll: true });
  }, [step]);
  useLayoutEffect(() => {
    if (step === "waiting" && focusRenewedLink.current) {
      const link = footer?.querySelector<HTMLAnchorElement>(
        "[data-telegram-open-chat]",
      );
      if (link) {
        link.focus();
        focusRenewedLink.current = false;
      }
    } else if (step !== "expired") {
      focusRenewedLink.current = false;
    }
  }, [connect, footer, step]);
  useEffect(
    () => () => {
      if (lastStep.current === "create")
        rememberTelegramSetup(account, target, false);
    },
    [account, target],
  );

  const extra = (
    <>
      {target.kind === "agent" && detail.data && (
        <p className="text-sm">
          {detail.data.sharing === "private"
            ? t.synths.privateNotice(name)
            : strings.setup.before.synth({ name })}
        </p>
      )}
      {target.kind === "agent" &&
        data?.policies.some(
          (policy) =>
            policy.instance_id === target.id && policy.policy === "protected",
        ) && <p className="text-sm">{strings.setup.protected({ name })}</p>}
    </>
  );

  return (
    <Dialog
      open
      historyEntry={false}
      onOpenChange={(open) => {
        if (!open) closeTelegramSetup();
      }}
    >
      <DialogContent
        returnFocus={returnFocus}
        onCloseAutoFocus={(event) => {
          if (step !== "done" || returnFocus.current?.isConnected) return;
          const key = telegramTargetOf(target);
          const rows = document.querySelectorAll<HTMLElement>(
            "[data-telegram-target]",
          );
          const row = Array.from(rows).find(
            (element) => element.dataset.telegramTarget === key,
          );
          const link = row?.querySelector<HTMLAnchorElement>(
            "[data-telegram-open]",
          );
          if (link) {
            event.preventDefault();
            link.focus();
          }
        }}
        aria-describedby={undefined}
        className="telegram-setup-dialog flex min-w-0 flex-col gap-0 [overflow-wrap:anywhere]"
        onOpenAutoFocus={(event) => {
          const heading = content.current
            ?.closest('[data-slot="dialog-content"]')
            ?.querySelector<HTMLElement>("[data-telegram-step-title]");
          if (heading) {
            event.preventDefault();
            heading.focus({ preventScroll: true });
          }
        }}
      >
        <DialogHeader className="min-h-11 shrink-0 justify-center border-b">
          <DialogTitle
            className="line-clamp-2 text-base focus:outline-none"
            data-telegram-step-title={step === "done" ? "" : undefined}
            tabIndex={step === "done" ? -1 : undefined}
          >
            {step === "done"
              ? strings.setup.done.title({ name })
              : strings.setup.title({ name })}
          </DialogTitle>
        </DialogHeader>
        <div role="status" className="sr-only">
          {announcement && `${announcement}.`}
        </div>
        <div
          ref={content}
          className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain py-3"
        >
          {isPending ? (
            <p className="text-muted-foreground text-sm">{t.common.loading}</p>
          ) : isError && !data ? (
            <p>{strings.unavailable.loadError}</p>
          ) : blocking ? (
            <div className="text-sm">{explanation}</div>
          ) : bot && view && stopsSetup(view.row) ? (
            <SetupFault view={view} target={target} />
          ) : stage !== "steps" && bot && view ? (
            stage === "done" ? (
              <>
                {view.execution && (
                  <TelegramExecutionNotice
                    reason={view.execution.reason}
                    name={name}
                  />
                )}
                <DoneScreen
                  bot={bot}
                  name={name}
                  firstBot={firstBot}
                  footer={footer}
                />
              </>
            ) : (
              <StepThree
                key={stage}
                bot={bot}
                name={name}
                connect={connect}
                expired={stage === "expired"}
                footer={footer}
                focusRenewedLink={focusRenewedLink}
              />
            )
          ) : step === "before" ? (
            <section className="space-y-3">
              <p className="text-sm">{strings.setup.intro({ name })}</p>
              <StepHeading title={strings.setup.before.title} />
              <BeforeDetails />
              {extra}
              <StageAction footer={footer}>
                <Button type="button" onClick={() => setContinueSetup(true)}>
                  {strings.setup.continue}
                </Button>
              </StageAction>
            </section>
          ) : step === "paste" ? (
            <StepTwo
              target={target}
              name={name}
              needsZone={data?.settings === null && !browserTimeZone()}
              isFirst={data?.settings === null}
              onAdded={setFirstBot}
              footer={footer}
              copied={copied}
              onBack={() => {
                setPasteStep(false);
                setContinueSetup(true);
              }}
            />
          ) : (
            <StepOne
              target={target}
              name={name}
              footer={footer}
              extra={extra}
              hasBot={!!data?.bots.length}
              phoneLink={ownAddress}
              onPaste={() => setPasteStep(true)}
              onBotFather={() => {
                rememberTelegramSetup(account, target, true);
                setCopied(null);
                setPasteStep(true);
              }}
              onCopied={setCopied}
            />
          )}
        </div>
        <DialogFooter
          ref={setFooter}
          className="shrink-0 border-t [&:empty]:hidden [&>*]:w-full md:[&>*]:w-auto"
        />
      </DialogContent>
    </Dialog>
  );
}
