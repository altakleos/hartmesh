"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAIModels, useSlow } from "@/core/ai-models/hooks";
import type { SourceContext } from "@/core/ai-models/source-line";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { MODELS_QUERY_KEY } from "@/core/models/hooks";

import { ProviderKeysSection } from "../provider-keys-section";

import { DefaultModel } from "./default-model";
import { FirstScreen, Notice } from "./first-screen";
import { openAIModelsLayer, useAIModelsLayer } from "./layer";

export function AIModelsSection() {
  const { user } = useAuth();
  return user?.system_role === "admin" ? <Screens /> : null;
}

function Screens() {
  const { t } = useI18n();
  const copy = t.aiModels;
  const { providerName } = useBranding();
  const query = useAIModels();
  const client = useQueryClient();
  const { user } = useAuth();
  const layer = useAIModelsLayer(true);
  const slow = useSlow(query.isFetching);
  const [changed, setChanged] = useState(false);
  const conflicted = useRef(false);
  const retry = useRef<HTMLButtonElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const opened = useRef(layer);

  // Back from a screen that leads on: focus the row that opened it.
  useEffect(() => {
    const from = opened.current;
    opened.current = layer;
    if (from && !layer)
      root.current
        ?.querySelector<HTMLElement>(`[data-lead="${from}"]`)
        ?.focus();
  }, [layer]);
  useEffect(() => {
    if (query.isError && query.data) retry.current?.focus();
    else if (changed) said.current?.focus();
  }, [changed, query.isError, query.data]);

  const refresh = async (conflict = false) => {
    conflicted.current = conflict;
    for (const queryKey of [
      ["ai-models-summary", user?.id],
      ["features", user?.id],
      MODELS_QUERY_KEY,
    ])
      void client.invalidateQueries({ queryKey });
    const result = await query.refetch();
    if (!result.isSuccess) return;
    setChanged(conflict);
    return result.data.models;
  };
  const failed = (
    <Notice title={copy.load.failed}>
      <Button
        type="button"
        variant="outline"
        ref={retry}
        disabled={query.isFetching}
        onClick={() => void refresh(conflicted.current)}
      >
        {query.isFetching
          ? slow
            ? copy.load.slow
            : copy.load.loading
          : copy.load.retry}
      </Button>
    </Notice>
  );

  let body;
  if (layer === "keys" || layer === "search") {
    body = <ProviderKeysSection kind={layer === "keys" ? "models" : "tools"} />;
  } else if (query.isError || !query.data) {
    return query.isError ? (
      failed
    ) : (
      <p role="status" className="text-muted-foreground text-sm">
        {slow ? copy.load.slow : copy.load.loading}
      </p>
    );
  } else {
    const { models, keys } = query.data;
    const context: SourceContext = {
      copy,
      provider: providerName ?? null,
      keys: keys.keys,
      providers: models.model_providers,
    };
    const shared = {
      models,
      context,
      refresh,
      onAct: setChanged,
    };
    body =
      layer === "default" ? (
        <DefaultModel {...shared} />
      ) : (
        <FirstScreen {...shared} onOpen={openAIModelsLayer} />
      );
  }

  return (
    <div ref={root} className="space-y-4">
      {changed && (
        <p
          ref={said}
          tabIndex={-1}
          role="status"
          className="text-sm font-medium"
        >
          {copy.changed}
        </p>
      )}
      {body}
    </div>
  );
}
