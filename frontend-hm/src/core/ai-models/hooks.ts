"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { fillEntry } from "@/core/connections/presentation";
import { selectAIModelsAttention } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";
import { offersWhereTextGoes } from "@/core/features/where-text-goes";
import { useI18n } from "@/core/i18n/hooks";

import { loadAIModels, loadCompanyKeys, loadSummary } from "./api";
import { firstKeyProvider } from "./source-line";
import { isAbsent, loadWhere, type Where } from "./where";

function useAdministrator() {
  const { user } = useAuth();
  return { administrator: user?.system_role === "admin", id: user?.id ?? null };
}

/**
 * *companies*: load the recipients as well. `told` is false without the server
 * feature. `where` can be null despite `told`, after an error; the switches then
 * only work in the direction of off.
 */
export function useAIModels(
  editingKey = false,
  enabled = true,
  companies = false,
) {
  const { administrator, id } = useAdministrator();
  const { locale } = useI18n();
  const client = useQueryClient();
  return useQuery({
    queryKey: ["ai-models", id, ...(companies ? [locale] : [])],
    // Keep an open question tied to the version the reader saw.
    refetchOnWindowFocus: !editingKey,
    refetchOnReconnect: !editingKey,
    queryFn: async ({ signal }) => {
      const offered = companies
        ? await offersWhereTextGoes(client, id, "admin")
        : false;
      let told = offered !== false;
      const load = () =>
        Promise.all([
          loadAIModels(signal),
          loadCompanyKeys(signal),
          told
            ? loadWhere(locale, signal).catch((reason: unknown) => {
                if (offered === null && isAbsent(reason)) told = false;
                console.warn("Where the text goes can't be read", reason);
                return null;
              })
            : null,
        ]);
      const whole = ([{ rows }, , where]: Awaited<ReturnType<typeof load>>) =>
        !where || rows.every(({ name }) => where.models.has(name));
      let answers = await load();
      // Two answers of two moments: a model came in between.
      if (!whole(answers)) answers = await load();
      const [models, keys] = answers;
      const where: Where | null = whole(answers) ? answers[2] : null;
      const sources = { keys: keys.keys, providers: models.model_providers };
      for (const { asked } of models.rows) {
        if (
          asked[0]?.kind === "company" &&
          !firstKeyProvider(asked, sources)?.trim()
        )
          throw new Error("Missing billing destination");
      }
      return { models, keys, where, told };
    },
    enabled: administrator && enabled,
    retry: false,
  });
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
