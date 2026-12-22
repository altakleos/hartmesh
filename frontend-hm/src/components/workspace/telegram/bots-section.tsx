"use client";

import { useQueryClient } from "@tanstack/react-query";
import { InfoIcon } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Fragment, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { CompanyButton } from "@/components/workspace/channels/parts";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAgents } from "@/core/agents/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding, useTelegram } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import type { Bot } from "@/core/telegram-bots/api";
import {
  useTelegramBots,
  useTelegramClock,
  useTelegramReader,
} from "@/core/telegram-bots/hooks";
import {
  useTelegramInstanceDiscovery,
  useTelegramInstanceDetail,
} from "@/core/telegram-bots/instance-hooks";
import { instanceConnectBlock } from "@/core/telegram-bots/instance-state";
import {
  MESSAGE_SETTINGS_SHOWN,
  rowOf,
  sectionNoticeOf,
  telegramNeedsCompanySetup,
  telegramPaused,
  targetRowsOf,
} from "@/core/telegram-bots/rows";
import { telegramText } from "@/core/telegram-bots/text";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";

import { TelegramAdminBlock } from "./admin-block";
import { TelegramBotRow, TelegramExecutionNotice } from "./bot-row";
import { TelegramInstanceSettingsRow } from "./instance-settings-row";
import { TelegramRemovedNotices } from "./removed-notices";
import { TelegramRowDialog, type TelegramRowDialogState } from "./row-dialogs";
import { TelegramSettingsBlock } from "./settings-block";
import {
  openTelegramSetup,
  telegramHistoryState,
  useTelegramPageState,
} from "./setup-dialog-store";
import { TelegramTokenDialog } from "./token-dialog";
import { WRAPS } from "./wraps";

const LIST_INTERVAL_MS = 10_000;

/** One row per target, the notice for the whole section, and the blocks under them. */
export function TelegramBotsSection({
  companyPage = false,
}: {
  /** The company's numbers and switch stand on a page of their own. */
  companyPage?: boolean;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const strings = t.telegramBots;
  const feature = useTelegram();
  const { user } = useAuth();
  const discovery = useTelegramInstanceDiscovery();
  const reader = useTelegramReader();
  const { providerName, supportURL } = useBranding();
  const { agents, isLoading: agentsLoading } = useAgents();
  const list = useTelegramBots({ refetchInterval: LIST_INTERVAL_MS });
  const now = useTelegramClock();
  const { replaced } = useTelegramPageState();
  const [status, setStatus] = useState("");
  const statusLine = useRef<HTMLParagraphElement>(null);
  /** A bot just removed, until the focus has a place again. */
  const [removed, setRemoved] = useState<{
    bot: string;
    target: string | null;
  } | null>(null);
  const [dialog, setDialog] = useState<TelegramRowDialogState | null>(null);
  const searchParams = useSearchParams();
  const data = list.data;
  const missingList = data === undefined;
  const bots = data?.bots ?? [];
  const limits = data?.limits ?? { per_person: 0, used: 0 };
  const notice = sectionNoticeOf(feature, bots.length > 0);
  const atLimit = data !== undefined && limits.used >= limits.per_person;
  const values = { ...reader, count: limits.used };
  const blocked = notice
    ? telegramText(strings, notice.key, values)
    : atLimit
      ? telegramText(strings, "unavailable.limitPerson", values)
      : null;
  const paused = telegramPaused(feature);
  const rows = targetRowsOf({
    chatName: strings.chatName,
    agentNames: agents.map((agent) => agent.name),
    bots,
    instances: discovery.instances,
    // Nothing can be added while an administrator keeps Telegram off.
  }).filter((row) => row.bot !== null || !paused);
  const wanted = searchParams.has("telegram_setup")
    ? null
    : searchParams.get("telegram");
  const wantedRow = rows.find(
    ({ target }) => target !== null && telegramTargetOf(target) === wanted,
  );
  const wantedDetail = useTelegramInstanceDetail(
    wantedRow?.bot ? undefined : wantedRow?.instance,
  );
  const firstInstance = rows.find((row) => row.target?.kind === "agent");
  // A late answer closes its own dialog, never one opened since.
  const closeDialog = (mine: TelegramRowDialogState) =>
    setDialog((open) => (open === mine ? null : open));

  // An address that names a row: the row takes the focus, or its set-up opens.
  useEffect(() => {
    if (wanted === null || data === undefined || agentsLoading) {
      return;
    }
    const row = wantedRow;
    if (wanted.startsWith("agent.") && !row?.bot) {
      if (
        !discovery.complete ||
        (row?.instance && (wantedDetail.isPending || wantedDetail.isError))
      )
        return;
    }
    const cleared = new URL(window.location.href);
    if (cleared.searchParams.has("telegram_setup")) return;
    cleared.searchParams.delete("telegram");
    window.history.replaceState(telegramHistoryState(), "", cleared);
    if (row?.bot) {
      const element = [
        ...document.querySelectorAll<HTMLElement>("[data-telegram-target]"),
      ].find((element) => element.dataset.telegramTarget === wanted);
      element?.scrollIntoView();
      element?.focus();
    } else if (row?.target && blocked === null) {
      if (row.target.kind !== "agent") openTelegramSetup(row.target);
      else if (
        wantedDetail.data &&
        !instanceConnectBlock({
          instance: wantedDetail.data,
          telegram: feature,
          feature: discovery.feature,
          bots: data,
          canRead: !!user && hasCeiling(user.permissions, "agents:read"),
        })
      ) {
        openTelegramSetup({
          kind: "agent",
          id: wantedDetail.data.id,
          name: wantedDetail.data.name,
          access: wantedDetail.data.access,
        });
      }
    }
    // Runs when the address or the first answer arrives, and only then.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    wanted,
    missingList,
    agentsLoading,
    discovery.complete,
    wantedDetail.status,
  ]);

  useEffect(() => {
    // The question holds the focus until it closes, and the list reads later.
    if (!removed || dialog || data?.bots.some(({ id }) => id === removed.bot))
      return;
    const row = [
      ...document.querySelectorAll<HTMLElement>("[data-telegram-target]"),
    ].find((element) => element.dataset.telegramTarget === removed.target);
    // A list read late leaves the person where they have gone since.
    const at = document.activeElement;
    if (!at || at === document.body || at.matches('[role$="dialog"]'))
      // The row can go with its bot; what is said about it stays.
      (
        row?.querySelector<HTMLElement>("[data-telegram-connect]") ??
        row ??
        statusLine.current
      )?.focus({ preventScroll: true });
    setRemoved(null);
  }, [removed, data, dialog]);

  // The list is read again by itself, so it learns of the switch first.
  const switchedOn = data?.switched_on;
  const behind =
    (switchedOn === false && feature.enabled && feature.reason === null) ||
    (switchedOn === true && paused);
  useEffect(() => {
    if (behind) void client.invalidateQueries({ queryKey: ["features"] });
  }, [behind, client, list.dataUpdatedAt]);

  if (!feature.known) {
    return null;
  }

  const setupNeeded = telegramNeedsCompanySetup(feature);
  if (setupNeeded && !data && !list.isError) {
    return <p className="text-muted-foreground text-sm">{t.common.loading}</p>;
  }
  if (data && !bots.length && setupNeeded) {
    return (
      <div
        className="bg-accent flex items-start gap-2 rounded-lg p-3 text-sm"
        data-testid="telegram-notice"
        role="status"
      >
        <InfoIcon className="text-primary mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="space-y-2">
          <p>{strings.unavailable.notSetUp}</p>
          {reader.admin ? (
            <>
              <p>
                {strings.unavailable.setupAskProvider({
                  provider: reader.provider,
                })}
              </p>
              <ProviderSupportLink
                provider={providerName}
                supportURL={supportURL}
              />
            </>
          ) : (
            <p>{strings.unavailable.setupAskAdmin}</p>
          )}
        </div>
      </div>
    );
  }

  return (
    <section className="space-y-6">
      {notice ? (
        <div
          className="rounded-lg border p-3 text-sm"
          data-testid="telegram-notice"
          role="status"
        >
          <p>{telegramText(strings, notice.key, values)}</p>
          {paused && reader.admin && companyPage ? (
            <div className="mt-2">
              <CompanyButton />
            </div>
          ) : null}
          {notice.ending &&
          !reader.admin &&
          notice.key !== "unavailable.hostChanged" ? (
            <p>{strings.unavailable.askAdmin}</p>
          ) : null}
          {notice.ending && reader.admin ? (
            <>
              {notice.next ? (
                <p>{strings.unavailable.next({ provider: reader.provider })}</p>
              ) : null}
              <ProviderSupportLink
                provider={providerName}
                supportURL={supportURL}
              />
              {feature.reasonCode ? (
                <p className="text-muted-foreground text-xs">
                  {strings.unavailable.reference({ code: feature.reasonCode })}
                </p>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
      <p className="text-sm">
        {agents.length
          ? strings.list.introWithCustomAgents
          : strings.list.intro}
      </p>
      <p
        ref={statusLine}
        tabIndex={-1}
        aria-live="polite"
        className={status ? "text-ok text-sm outline-none" : "sr-only"}
      >
        {status}
      </p>
      <TelegramRemovedNotices events={data?.removed_bots ?? []} />
      {data === undefined && !list.isError ? (
        <p className="text-muted-foreground text-sm">{t.common.loading}</p>
      ) : data === undefined ? (
        <div className="space-y-2">
          <p className="text-sm">{strings.unavailable.loadError}</p>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void list.refetch()}
          >
            {strings.action.tryAgain}
          </Button>
        </div>
      ) : (
        <ul>
          {rows.map((row) =>
            row.target?.kind === "agent" ? (
              <Fragment key={telegramTargetOf(row.target)}>
                {row === firstInstance &&
                discovery.feature.known &&
                discovery.feature.execution === "unavailable" ? (
                  <li
                    data-testid="telegram-instance-notice"
                    className="border-border border-b py-3"
                  >
                    <TelegramExecutionNotice
                      reason={discovery.feature.reason}
                    />
                  </li>
                ) : null}
                <TelegramInstanceSettingsRow
                  row={row}
                  complete={discovery.complete}
                  now={now}
                  replaced={row.bot ? replaced.has(row.bot.id) : false}
                  onDialog={setDialog}
                  onStatus={setStatus}
                />
              </Fragment>
            ) : (
              <TelegramBotRow
                key={row.target ? telegramTargetOf(row.target) : row.bot?.id}
                row={row}
                disabledBecause={blocked}
                now={now}
                onDialog={setDialog}
                onStatus={setStatus}
                view={rowOf({
                  name: row.name,
                  bot: row.bot,
                  feature,
                  reader,
                  now,
                  replaced: row.bot ? replaced.has(row.bot.id) : false,
                })}
              />
            ),
          )}
        </ul>
      )}
      {discovery.pending ? (
        <p className="text-muted-foreground text-sm">{t.common.loading}</p>
      ) : null}
      {discovery.error ? (
        <div className="space-y-2">
          <p role="alert">{strings.unavailable.loadError}</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void discovery.retry()}
          >
            {strings.action.tryAgain}
          </Button>
        </div>
      ) : null}
      {data && limits.used >= limits.per_person - 2 ? (
        <p className="text-muted-foreground text-sm">
          {strings.list.count({
            used: limits.used,
            limit: limits.per_person,
          })}
        </p>
      ) : null}
      {atLimit ? (
        <p className="text-sm">
          {strings.unavailable.limitPerson({ count: limits.used })}
        </p>
      ) : null}
      {bots.length > 0 ? (
        <section className="space-y-2">
          <h3 className="font-medium">{strings.lost.title}</h3>
          <p className="text-muted-foreground text-sm">{strings.lost.body}</p>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className={WRAPS}
            onClick={() => setDialog({ kind: "lost", count: bots.length })}
          >
            {strings.lost.button}
          </Button>
        </section>
      ) : null}
      {data?.settings ? (
        <TelegramSettingsBlock
          key={JSON.stringify([user?.id, user?.system_role])}
          settings={data.settings}
          showMessageSettings={MESSAGE_SETTINGS_SHOWN}
        />
      ) : null}
      {reader.admin && !companyPage ? <TelegramAdminBlock /> : null}
      {dialog?.kind === "token" ? (
        <TelegramTokenDialog
          bot={dialog.bot}
          name={dialog.name}
          onClose={() => closeDialog(dialog)}
        />
      ) : dialog ? (
        <TelegramRowDialog
          dialog={dialog}
          onClose={() => closeDialog(dialog)}
          onSuccess={(message, bot) => {
            setStatus(message);
            if (dialog.kind === "remove" && bot) {
              const target = rows.find((row) => row.bot?.id === bot.id)?.target;
              setRemoved({
                bot: bot.id,
                target: target ? telegramTargetOf(target) : null,
              });
            }
          }}
          onPasteToken={(bot: Bot, name: string) =>
            setDialog({ kind: "token", bot, name })
          }
        />
      ) : null}
    </section>
  );
}
