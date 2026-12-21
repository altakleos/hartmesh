"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { fillEntry } from "@/core/connections/presentation";
import { selectAIModelsAttention } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

import {
  loadAIModels,
  loadCompanyKeys,
  loadSearchKeys,
  loadSummary,
} from "./api";
import { firstKeyProvider } from "./source-line";

function useAdministrator() {
  const { user } = useAuth();
  return { administrator: user?.system_role === "admin", id: user?.id ?? null };
}

export function useAIModels(editingKey = false, enabled = true) {
  const { administrator, id } = useAdministrator();
  return useQuery({
    queryKey: ["ai-models", id],
    // Keep an open question tied to the version the reader saw.
    refetchOnWindowFocus: !editingKey,
    refetchOnReconnect: !editingKey,
    queryFn: async ({ signal }) => {
      const [models, keys] = await Promise.all([
        loadAIModels(signal),
        loadCompanyKeys(signal),
      ]);
      const sources = { keys: keys.keys, providers: models.model_providers };
      for (const { asked } of models.rows) {
        if (
          asked[0]?.kind === "company" &&
          !firstKeyProvider(asked, sources)?.trim()
        )
          throw new Error("Missing billing destination");
      }
      return { models, keys };
    },
    enabled: administrator && enabled,
    retry: false,
  });
}

export function useSearchKeys() {
  const { administrator, id } = useAdministrator();
  const client = useQueryClient();
  const queryKey = ["ai-models", id, "search"];
  const search = useQuery({
    queryKey,
    queryFn: ({ signal }) => loadSearchKeys(signal),
    enabled: administrator,
    retry: false,
  });
  return { search, retry: () => client.resetQueries({ queryKey }) };
}

export function useAIModelsEntryValue(): string | undefined {
  const { administrator, id } = useAdministrator();
  const { t } = useI18n();
  const summary = useQuery({
    queryKey: ["ai-models-summary", id],
    queryFn: ({ signal }) => loadSummary(signal),
    enabled: administrator,
    retry: false,
  });
  const attention = useAIModelsAttention();
  if (!administrator) return undefined;
  const copy = t.aiModels.entry;
  if (attention) return copy.attention;
  const on = summary.data?.switched_on;
  if (on === undefined) return undefined;
  return on === 1 ? copy.one : fillEntry(copy.many, { n: on });
}

export function useAIModelsAttention(): boolean {
  const { administrator } = useAdministrator();
  const { data } = useFeatures(selectAIModelsAttention, {
    enabled: administrator,
  });
  return administrator && data === true;
}

/** True once `pending` has lasted ten seconds without an answer. */
export function useSlow(pending: boolean, after = 10_000) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setSlow(false);
    if (!pending) return;
    const timer = setTimeout(() => setSlow(true), after);
    return () => clearTimeout(timer);
  }, [pending, after]);
  return pending && slow;
}
