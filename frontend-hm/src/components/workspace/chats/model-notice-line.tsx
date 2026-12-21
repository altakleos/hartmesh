import { useQuery } from "@tanstack/react-query";
import { XIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { loadSummary } from "@/core/ai-models/api";
import {
  useAIModels,
  useAIModelsAttention,
  useSlow,
} from "@/core/ai-models/hooks";
import { byStart, noticeText } from "@/core/ai-models/notices";
import { useAuth } from "@/core/auth/AuthProvider";
import { fillEntry } from "@/core/connections/presentation";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

import { OpenAIModels } from "./open-ai-models";

export function ModelNoticeLine() {
  const { user } = useAuth();
  return user?.system_role === "admin" ? (
    <Lines key={user.id} account={user.id} />
  ) : null;
}

function readClosed(storageKey: string): string[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    if (Array.isArray(ids)) return ids.filter((id) => typeof id === "string");
  } catch {
    // Storage may be unavailable in a private window.
  }
  return [];
}

function Lines({ account }: { account: string }) {
  const attention = useAIModelsAttention();
  const lastRead = useRef(attention);
  const { providerName } = useBranding();
  const { locale, t } = useI18n();
  const copy = t.aiModels;
  const storageKey = `model-notices:${account}`;
  const [closed, setClosed] = useState(() => readClosed(storageKey));
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === storageKey || !event.key)
        setClosed(readClosed(storageKey));
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [storageKey]);
  const summary = useQuery({
    queryKey: ["ai-models-summary", account],
    queryFn: ({ signal }) => loadSummary(signal),
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    retry: false,
  });
  const { refetch } = summary;
  useEffect(() => {
    // Refetch during a first load joins that same request. Wait for it to
    // settle before reading the summary for the new attention state.
    if (summary.isFetching || lastRead.current === attention) return;
    lastRead.current = attention;
    void refetch();
  }, [attention, refetch, summary.isFetching]);
  const issues = byStart(
    (summary.data?.notices ?? []).filter(
      (n) => n.asks && !closed.includes(n.id),
    ),
  );
  const details = useAIModels(true, issues.length > 0);
  const slow = useSlow(summary.isFetching);
  const root = useRef<HTMLDivElement>(null);
  function dismiss(id: string) {
    const ids = [...new Set([...readClosed(storageKey), ...closed, id])];
    setClosed(ids);
    try {
      localStorage.setItem(storageKey, JSON.stringify(ids));
    } catch {
      /* Keep the dismissal for this visit. */
    }
    const next = issues[0]?.id === id ? 1 : 0;
    if (issues.length > 1)
      root.current?.children[next]?.querySelector("button")?.focus();
    else root.current?.parentElement?.querySelector("textarea")?.focus();
  }
  if (!issues.length && !(attention && (summary.isError || slow))) return null;
  return (
    <div
      ref={root}
      aria-live="polite"
      className="mb-2 max-h-[28dvh] shrink-0 space-y-2 overflow-y-auto rounded-lg text-sm"
    >
      {issues.map((item) => {
        const data = details.data;
        const missingProvider =
          item.key?.kind === "company" &&
          item.key.model_provider &&
          !data?.models.model_providers[item.key.model_provider];
        const title =
          data && !missingProvider
            ? noticeText(
                item,
                data.models.rows,
                {
                  copy,
                  provider: providerName,
                  providers: data.models.model_providers,
                  keys: data.keys.keys,
                },
                locale,
              ).summaryTitle
            : copy.notices.general;
        return (
          <div
            key={item.id}
            className="bg-warn-bg text-foreground flex items-center gap-2 rounded-lg px-3 py-1"
          >
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 [overflow-wrap:anywhere]">
              <span className="font-medium">{title}</span>
              <OpenAIModels />
            </div>
            <button
              type="button"
              aria-label={fillEntry(copy.notices.dismiss, { title })}
              className="control-target grid shrink-0 place-items-center"
              onClick={() => dismiss(item.id)}
            >
              <XIcon aria-hidden className="size-4" />
            </button>
          </div>
        );
      })}
      {attention && (slow || summary.isError) && (
        <div className="bg-warn-bg rounded-lg px-3 py-1">
          {slow ? copy.load.slow : copy.load.failed}
          {summary.isError && (
            <button
              type="button"
              className="control-target underline"
              onClick={() => void refetch()}
            >
              {copy.load.retry}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
