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
import { closeSettingsLayers } from "../settings-dialog-store";

import { AddKey } from "./add-key";
import { DefaultModel } from "./default-model";
import { FirstScreen, Notice } from "./first-screen";
import { KeysList, type Selection } from "./keys-list";
import { openAIModelsLayer, useAIModelsLayer } from "./layer";

export function AIModelsSection() {
  const { user } = useAuth();
  return user?.system_role === "admin" ? <Screens key={user.id} /> : null;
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
  const [selection, select] = useState<Selection>();
  const [adding, setAdding] = useState(false);
  const { refetch } = query;

  useEffect(() => {
    if (layer === "keys") void refetch();
  }, [layer, refetch]);

  function showKey(key: Selection) {
    select(key);
    openAIModelsLayer("detail");
  }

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
  if (layer === "manage" || layer === "search") {
    body = (
      <ProviderKeysSection kind={layer === "manage" ? "models" : "tools"} />
    );
  } else if (
    !query.data ||
    (query.isError && !(layer === "check" || layer === "choose"))
  ) {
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
      layer === "keys" || layer === "detail" ? (
        <KeysList
          models={models}
          keys={keys}
          selection={layer === "detail" ? selection : undefined}
          showKey={showKey}
          adding={adding}
        />
      ) : layer === "add" || layer === "check" || layer === "choose" ? (
        <AddKey
          layer={layer}
          setAdding={setAdding}
          refresh={() => {
            void refresh();
            void client.invalidateQueries({
              queryKey: ["ai-models", user?.id],
              exact: true,
              refetchType: "none",
            });
          }}
          saved={(key, signal) =>
            closeSettingsLayers(() => {
              if (signal.aborted) return;
              openAIModelsLayer("keys");
              showKey(key);
            })
          }
        />
      ) : layer === "default" ? (
        <DefaultModel {...shared} />
      ) : (
        <FirstScreen {...shared} onOpen={openAIModelsLayer} />
      );
  }

  return (
    <div
      ref={root}
      className={
        layer === "choose" || layer === "check"
          ? "flex min-h-0 flex-1 flex-col gap-4"
          : "space-y-4"
      }
    >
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
      {query.isError &&
        query.data &&
        (layer === "check" || layer === "choose") &&
        failed}
      {body}
    </div>
  );
}
