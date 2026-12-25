import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { useChannelProviders } from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import { selectFirstPage } from "@/core/features/api";
import { useFeatures, useTelegram } from "@/core/features/hooks";
import { useTelegramBots } from "@/core/telegram-bots/hooks";

import { fetchFirstPage, reportSeen } from "./api";
import {
  chooseRows,
  localDay,
  millisecondsToTomorrow,
  type ChatApp,
  type FirstPage,
} from "./rows";

/** The chat apps this person could connect now, in the order of "Channels". */
export function useChatApps(enabled: boolean): {
  ready: boolean;
  apps: ChatApp[];
} {
  const telegram = useTelegram(enabled);
  const bots = useTelegramBots({ enabled });
  const channels = useChannelProviders(enabled);
  const usesTelegram = telegram.enabled && telegram.bots === "ready";
  const ready =
    !enabled ||
    (!telegram.isLoading &&
      !channels.isLoading &&
      (!usesTelegram || !bots.isLoading));
  const apps: ChatApp[] = [];
  if (
    telegram.known &&
    usesTelegram &&
    bots.data &&
    !bots.data.bots.some((bot) => bot.agent_kind === "lead_agent")
  )
    apps.push({ id: "telegram", name: "Telegram" });
  for (const provider of channels.enabled ? channels.providers : []) {
    if (
      provider.provider !== "telegram" &&
      isOn(provider) &&
      provider.running &&
      provider.personal_binding_enabled !== false &&
      !provider.unavailable_reason &&
      provider.connection_status !== "connected"
    )
      apps.push({ id: provider.provider, name: provider.display_name });
  }
  return { ready, apps };
}

/** Report the rows as seen while the page can be seen, once for each day. */
function useReportSeen(account: string | undefined, rows: { key: string }[]) {
  useEffect(() => {
    if (!account || !rows.length) return;
    let reported = "";
    let timer = 0;
    let retry = 0;
    let wait = 60_000;
    const report = () => {
      const day = localDay();
      if (document.visibilityState !== "visible" || day === reported) return;
      reported = day;
      void reportSeen(
        account,
        day,
        rows.map((row) => row.key),
      ).then(
        () => {
          wait = 60_000;
        },
        () => {
          // Tried again after a while, each time a longer one.
          if (reported === day) reported = "";
          window.clearTimeout(retry);
          retry = window.setTimeout(report, wait);
          wait *= 2;
        },
      );
    };
    const atMidnight = () => {
      timer = window.setTimeout(() => {
        report();
        atMidnight();
      }, millisecondsToTomorrow() + 1000);
    };
    report();
    atMidnight();
    document.addEventListener("visibilitychange", report);
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(retry);
      document.removeEventListener("visibilitychange", report);
    };
  }, [account, rows]);
}

const NONE: { key: string }[] = [];

/** Longest delay of the greeting, so that it doesn't jump when the rows arrive. */
const HOLD_MS = 3_000;

/**
 * The rows of one visit to a new chat. What is drawn stays as it is until the
 * next visit, and nothing is added under somebody who is already typing.
 */
export function useStarterRows({
  offered,
  visit,
  speak,
  ready,
  occupied,
  noModel = false,
  waiting = false,
}: {
  /** Something shown above the rows is still being read. */
  waiting?: boolean;
  /** Nothing can answer, so only the company's row invites to anything. */
  noModel?: boolean;
  /** This is a new chat with the main assistant. */
  offered: boolean;
  visit: string;
  speak: boolean;
  /** Everything that belongs in the box is there. */
  ready: boolean;
  /** The box holds something, so no rows are put above it. */
  occupied: () => boolean;
}) {
  const { user } = useAuth();
  const account = user?.id;
  const feature = useFeatures(selectFirstPage, { enabled: offered });
  const on = offered && !!account && feature.data === true;
  const answer = useQuery({
    queryKey: ["first-page", account, visit],
    queryFn: ({ signal }) => fetchFirstPage(account!, localDay(), signal),
    enabled: on,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const chat = useChatApps(
    on && !!answer.data?.rows.some((row) => row.does === "chat_app"),
  );
  const [drawn, setDrawn] = useState<
    FirstPage & { visit: string; apps: ChatApp[] }
  >();
  const occupiedRef = useRef(occupied);
  occupiedRef.current = occupied;
  const settled =
    on &&
    ready &&
    !waiting &&
    !!answer.data &&
    chat.ready &&
    drawn?.visit !== visit;
  useEffect(() => {
    if (!settled) return;
    const taken = occupiedRef.current();
    setDrawn({
      visit,
      rows: taken
        ? []
        : chooseRows(answer.data.rows, { speak, chatApps: chat.apps }),
      synths: taken ? [] : answer.data.synths,
      company: taken ? null : answer.data.company,
      apps: chat.apps,
    });
    // Taken once: later answers do not redraw a page that is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settled]);
  // What stands above the box appears at once, so that nothing shown moves
  // when the rows come. Where they take too long it appears without them, and
  // this visit gets none.
  const [late, setLate] = useState<string>();
  useEffect(() => {
    if (!offered) return;
    const timer = window.setTimeout(() => {
      setLate(visit);
      setDrawn((drawn) =>
        drawn?.visit === visit
          ? drawn
          : { visit, rows: [], synths: [], company: null, apps: [] },
      );
    }, HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [offered, visit]);
  const current = on && drawn?.visit === visit ? drawn : undefined;
  // Only where the server is known to offer rows: a closed gate shows the
  // heading at once, as the release did.
  const held =
    offered &&
    feature.data === true &&
    !answer.isError &&
    drawn?.visit !== visit &&
    late !== visit;
  // The rows stay as drawn, but what one says of the chat apps follows them:
  // an app switched off meanwhile is no longer named, and with none the row goes.
  const apps = chat.ready && current ? chat.apps : (current?.apps ?? []);
  const rows = useMemo(
    () =>
      current?.rows.filter((row) => row.does !== "chat_app" || apps.length > 0),
    [current, apps.length],
  );
  const shown = useMemo(
    () => ({
      rows: (noModel ? undefined : rows) ?? [],
      synths: (noModel ? undefined : current?.synths) ?? [],
      company: current?.company ?? null,
    }),
    [current, rows, noModel],
  );
  const keys = useMemo(
    () => [
      ...shown.synths,
      ...shown.rows,
      ...(shown.company ? [shown.company] : []),
    ],
    [shown],
  );
  useReportSeen(account, keys.length ? keys : NONE);
  return {
    on,
    held,
    /**
     * The fixed rows of the release, for wherever the server's are not known to
     * be offered: also while that is still being asked, so that a closed gate
     * shows them as the release did.
     */
    released: !offered || feature.data !== true,
    ...shown,
    apps,
  };
}
