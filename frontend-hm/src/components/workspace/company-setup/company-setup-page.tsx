"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CircleHelpIcon,
  CpuIcon,
  EyeIcon,
  PlugIcon,
  SmartphoneIcon,
  UsersRoundIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import { useAIModelsEntryValue } from "@/core/ai-models/hooks";
import {
  channelProviderQueryKey,
  useChannelProviders,
} from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import { useConnections } from "@/core/connections/hooks";
import {
  useBranding,
  useDocumentTitle,
  useSeats,
  useTelegram,
} from "@/core/features/hooks";
import { useCompanyPage } from "@/core/first-page/company";
import { nameList } from "@/core/i18n/name-list";
import { telegramPaused } from "@/core/telegram-bots/rows";
import { cn } from "@/lib/utils";

import {
  openPageOver,
  useSettingsDialog,
} from "../settings/settings-dialog-store";

import { useCompanySetupCopy } from "./copy";

type Row = {
  title: string;
  text?: string;
  icon: LucideIcon;
  done?: boolean;
  href?: string;
  open?: (from: HTMLElement) => void;
};

function Rows({ rows, inUse }: { rows: Row[]; inUse: string }) {
  return (
    <ul className="border-border divide-border divide-y border-y">
      {rows.map(({ title, text, icon: Icon, done, href, open }) => {
        const content = (
          <>
            {/* With large text on a small phone the words need the room. */}
            <span
              className={cn(
                "bg-muted text-primary grid size-9 shrink-0 place-items-center rounded-lg",
                done ? "@max-[16rem]:size-4" : "@max-[16rem]:hidden",
              )}
            >
              {done ? (
                <CheckIcon aria-hidden className="size-4" />
              ) : (
                <Icon aria-hidden className="size-4" />
              )}
            </span>
            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <span className="block text-sm font-semibold">{title}</span>
              {text && (
                <span className="text-muted-foreground block text-sm">
                  {text}
                </span>
              )}
            </span>
            {done && <span className="sr-only">{inUse}</span>}
            <ChevronRightIcon
              aria-hidden
              className="text-muted-foreground size-4 shrink-0 @max-[16rem]:hidden"
            />
          </>
        );
        const look =
          "control-target hover:bg-muted focus-visible:outline-ring flex w-full items-center gap-3 px-1 py-3 text-left";
        return (
          <li key={title} className="@container">
            {href ? (
              <a
                className={look}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                referrerPolicy="no-referrer"
              >
                {content}
              </a>
            ) : (
              <button
                type="button"
                className={look}
                onClick={(event) => open?.(event.currentTarget)}
              >
                {content}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** The administrators' page for setting the company up, one line for each step. */
export function CompanySetupPage() {
  const page = useCompanyPage();
  const router = useRouter();
  const { copy, product } = useCompanySetupCopy();
  useDocumentTitle(copy.entry(product), product);
  // The address tells nobody else anything about the company.
  const refused = page.offered === false;
  const client = useQueryClient();
  const settings = useSettingsDialog().open;
  const wasInSettings = useRef(settings);
  useEffect(() => {
    if (wasInSettings.current && !settings)
      for (const queryKey of [
        ["first-page-company"],
        ["connections"],
        ["features"],
        channelProviderQueryKey,
      ])
        void client.invalidateQueries({ queryKey });
    wasInSettings.current = settings;
  }, [client, settings]);
  useEffect(() => {
    if (refused) router.replace("/workspace/chats/new");
  }, [refused, router]);
  return (
    <WorkspaceContainer>
      <WorkspaceHeader
        backLink={
          <Link
            href="/workspace/chats/new"
            className="control-target flex items-center gap-1 text-sm"
          >
            <ChevronLeftIcon aria-hidden className="size-4 shrink-0" />
            {product}
          </Link>
        }
      />
      <WorkspaceBody className="overflow-y-auto">
        {page.data && <Content page={page} />}
        {page.failed && <Failed retry={page.retry} />}
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

function Failed({ retry }: { retry: () => void }) {
  const { copy } = useCompanySetupCopy();
  return (
    <div className="flex flex-col items-center gap-2 p-6 text-sm">
      <p role="alert">{copy.pageFailed}</p>
      <Button variant="outline" onClick={retry}>
        {copy.retry}
      </Button>
    </div>
  );
}

function Content({ page }: { page: ReturnType<typeof useCompanyPage> }) {
  const { copy, product, locale } = useCompanySetupCopy();
  const { providerName, providerLabel, supportURL } = useBranding();
  const connections = useConnections();
  const channels = useChannelProviders();
  const telegram = useTelegram();
  const seats = useSeats();
  const aiModels = useAIModelsEntryValue();
  const list = (names: string[], type: "conjunction" | "disjunction") =>
    nameList(names, locale, type);

  const tools = (connections.data?.services ?? []).filter(
    (service) => service.offered.company,
  );
  const inState = (state: "connected" | "needs-reconnect") =>
    tools
      .filter((service) => service.company?.state === state)
      .map((service) => service.name);
  const connected = inState("connected");
  const stale = inState("needs-reconnect");
  // Nothing is claimed while an answer is missing.
  const unchecked = (read: { data: unknown; isError: boolean }) =>
    read.isError && !read.data ? copy.unchecked : undefined;
  const answered = !!connections.data && !channels.isLoading && !channels.error;

  const people = seats?.inUse ?? page.data?.people ?? null;
  const free = seats ? Math.max(seats.allowed - seats.inUse, 0) : null;

  const apps: { name: string; on: boolean }[] = (
    channels.enabled ? channels.providers : []
  )
    .filter(
      (app) =>
        app.provider !== "telegram" &&
        !app.withdrawn &&
        (app.enabled || app.configured),
    )
    .map((app) => ({ name: app.display_name, on: isOn(app) }));
  const paused = telegramPaused(telegram);
  const bots = telegram.enabled && telegram.bots === "ready" && !paused;
  if (bots || paused) apps.unshift({ name: "Telegram", on: bots });
  const on = apps.filter((app) => app.on).map((app) => app.name);
  const onlyTelegram = apps.length === 1 && apps[0]!.name === "Telegram";

  const company: Row[] = [];
  if (tools.length || !connections.data)
    company.push({
      title: copy.tools,
      icon: PlugIcon,
      done: connected.length > 0,
      text: !connections.data
        ? unchecked(connections)
        : connected.length
          ? copy.connected(list(connected, "conjunction"), connected.length)
          : stale.length
            ? copy.again(list(stale, "conjunction"), stale.length)
            : copy.nothingConnected(tools.map((service) => service.name)),
      open: (from) => openPageOver("connections", "company", from),
    });
  company.push({
    title: copy.people,
    icon: UsersRoundIcon,
    done: (people ?? 0) >= 2,
    text:
      seats && free === 0
        ? copy.full(seats.allowed)
        : people === null
          ? undefined
          : people <= 1
            ? copy.alone(free)
            : copy.several(people, free),
    open: (from) => openPageOver("people", undefined, from),
  });
  if (apps.length || channels.error)
    company.push({
      title: apps.length
        ? copy.apps(
            list(
              apps.map((app) => app.name),
              "disjunction",
            ),
          )
        : copy.anyApp,
      icon: SmartphoneIcon,
      done: on.length > 0,
      text: on.length
        ? copy.on(list(on, "conjunction"), on.length)
        : channels.error
          ? copy.unchecked
          : copy.noneOn,
      open: (from) =>
        openPageOver(
          "channels",
          onlyTelegram ? "company/telegram" : "company",
          from,
        ),
    });

  const know: Row[] = [
    {
      title: copy.whoTitle,
      icon: EyeIcon,
      text: copy.whoSecond,
      open: (from) => openPageOver("who", undefined, from),
    },
    {
      title: copy.aiModels,
      icon: CpuIcon,
      text: aiModels,
      open: (from) => openPageOver("aiModels", undefined, from),
    },
  ];
  if (supportURL)
    know.push({
      title: copy.help,
      icon: CircleHelpIcon,
      text: copy.runs(providerLabel ?? providerName, product),
      href: supportURL,
    });

  const away = page.data?.away === true;
  const all = answered && company.every((row) => row.done);
  // The pressed control goes: the focus moves to the one in its place.
  const moveFocus = useRef(false);
  const stands = useCallback((button: HTMLButtonElement | null) => {
    if (!button || !moveFocus.current) return;
    moveFocus.current = false;
    button.focus();
  }, []);
  const put = (value: boolean) => {
    moveFocus.current = true;
    page.away.mutate(value);
  };
  const putAway = () => put(true);
  return (
    <div className="flex w-full max-w-2xl flex-col gap-4 p-4 md:p-6">
      <div>
        <h1 className="text-xl font-semibold [overflow-wrap:anywhere]">
          {copy.title(product)}
        </h1>
        <p className="text-muted-foreground text-sm">{copy.intro}</p>
      </div>
      {all && !away && (
        <div className="bg-primary/10 @container flex gap-3 rounded-lg p-4 text-sm">
          <CheckIcon
            aria-hidden
            className="text-primary size-4 shrink-0 @max-[16rem]:hidden"
          />
          <div className="flex min-w-0 flex-col items-start gap-2">
            <p>{copy.allInUse}</p>
            <p>{copy.allInUseHelp}</p>
            <Button
              ref={stands}
              variant="outline"
              disabled={page.away.isPending}
              onClick={putAway}
            >
              {copy.putAway}
            </Button>
          </div>
        </div>
      )}
      <Rows rows={company} inUse={copy.inUse} />
      <h2 className="text-sm font-semibold">{copy.goodToKnow}</h2>
      <Rows rows={know} inUse={copy.inUse} />
      <Footer>
        {away ? (
          <>
            <span role="status">{copy.isAway}</span>
            <Button
              ref={stands}
              variant="link"
              className="h-auto p-0 whitespace-normal"
              disabled={page.away.isPending}
              onClick={() => put(false)}
            >
              {copy.bringBack}
            </Button>
          </>
        ) : (
          !all && (
            <Button
              ref={stands}
              variant="link"
              className="h-auto p-0 whitespace-normal"
              disabled={page.away.isPending}
              onClick={putAway}
            >
              {copy.putAway}
            </Button>
          )
        )}
        {page.away.isError && <span role="alert">{copy.failed}</span>}
      </Footer>
    </div>
  );
}

function Footer({ children }: { children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      {children}
    </div>
  );
}
