"use client";

import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import { useEffect } from "react";
import { createPortal } from "react-dom";

import { hasCeiling } from "@/core/agent-instances/presentation";
import { useAgents } from "@/core/agents/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances, useTelegram } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useTelegramBots } from "@/core/telegram-bots/hooks";
import {
  useTelegramInstanceDetail,
  useTelegramInstanceDiscovery,
} from "@/core/telegram-bots/instance-hooks";
import { instanceConnectBlock } from "@/core/telegram-bots/instance-state";
import { sectionNoticeOf, targetRowsOf } from "@/core/telegram-bots/rows";
import { telegramTargetOf } from "@/core/telegram-bots/web-pages";

import {
  discardTelegramConnects,
  resetTelegramPageState,
  restoreTelegramSetup,
  retireTelegramSetup,
  useTelegramPageState,
} from "./setup-dialog-store";

/** In the body, after Settings: most presses come from there, and it covers the page. */
function Loading() {
  const { t } = useI18n();
  return createPortal(
    <div className="bg-background/80 fixed inset-0 z-50 grid place-items-center backdrop-blur-sm">
      <p role="status" className="text-muted-foreground text-sm">
        {t.common.loading}
      </p>
    </div>,
    document.body,
  );
}

// Loaded on first use: most sessions never open it, and it carries the QR encoder.
// On a slow phone that can take seconds, and a press must not look ignored.
const TelegramSetupDialog = dynamic(
  () => import("./setup-dialog").then((module) => module.TelegramSetupDialog),
  { loading: () => <Loading /> },
);

/** Resolve a freshly opened setup address from the existing verified lists. */
function RestoreSetup({ wanted }: { wanted: string }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const { agents } = useAgents();
  const { data } = useTelegramBots();
  const telegram = useTelegram();
  const feature = useAgentInstances();
  const { instances } = useTelegramInstanceDiscovery();
  const row =
    data &&
    targetRowsOf({
      chatName: t.telegramBots.chatName,
      agentNames: agents.map((agent) => agent.name),
      bots: data.bots,
      instances,
    }).find(({ target }) => target && telegramTargetOf(target) === wanted);
  const detail = useTelegramInstanceDetail(row?.instance);
  const candidate = row?.target;
  useEffect(() => {
    if (!candidate || !data) return;
    if (candidate.kind !== "agent") {
      if (
        row?.bot ||
        (!sectionNoticeOf(telegram, false) &&
          data.limits.used < data.limits.per_person)
      )
        restoreTelegramSetup(candidate);
      return;
    }
    if (
      !detail.data ||
      detail.isError ||
      !user ||
      !hasCeiling(user.permissions, "agents:read")
    )
      return;
    const instance = detail.data;
    if (
      row?.bot ||
      !instanceConnectBlock({
        instance,
        feature,
        telegram,
        bots: data,
        canRead: true,
      })
    ) {
      restoreTelegramSetup({
        kind: "agent",
        id: instance.id,
        name: instance.name,
        access: instance.access,
      });
    }
  }, [
    candidate,
    data,
    detail.data,
    detail.isError,
    feature,
    row?.bot,
    telegram,
    user,
  ]);
  return null;
}

/** Restore the child only after the Settings dialog has mounted. */
export function TelegramSetupFromSettings() {
  const { setup } = useTelegramPageState();
  const query = useSearchParams();
  const wanted = query?.has("telegram_setup") ? query.get("telegram") : null;
  return !setup && wanted ? <RestoreSetup wanted={wanted} /> : null;
}

/**
 * The one set-up dialog, opened from every place with `openTelegramSetup`. It sits
 * under the provider rebuilt per account, and the store does not, so what the
 * store holds ends here: a shared tab must not offer one person's agent to the next.
 */
export function TelegramSetupHost() {
  const { setup } = useTelegramPageState();
  const query = useSearchParams();
  const wanted = query?.has("telegram_setup") ? query.get("telegram") : null;
  useEffect(() => {
    if (!wanted) retireTelegramSetup();
  }, [wanted]);
  useEffect(
    () => () => {
      discardTelegramConnects();
      resetTelegramPageState();
    },
    [],
  );
  return setup ? (
    <TelegramSetupDialog key={telegramTargetOf(setup)} target={setup} />
  ) : wanted && !query?.has("settings") ? (
    <RestoreSetup wanted={wanted} />
  ) : null;
}
