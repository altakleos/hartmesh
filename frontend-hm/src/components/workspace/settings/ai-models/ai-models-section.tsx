"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAIModels, useSlow } from "@/core/ai-models/hooks";
import type { SourceContext } from "@/core/ai-models/source-line";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { MODELS_QUERY_KEY } from "@/core/models/hooks";

import { closeSettingsLayers } from "../settings-dialog-store";

import { AddKey } from "./add-key";
import { modelSettingsCopy } from "./copy";
import { DefaultModel } from "./default-model";
import { FirstScreen, Notice } from "./first-screen";
import { KeysList, type Selection } from "./keys-list";
import {
  isSearchLayer,
  openAIModelsLayer,
  openSearchLayer,
  useAIModelsLayer,
} from "./layer";
import { WebSearch } from "./web-search";

type TitleProps = {
  onTitle?: (name?: string) => void;
  onPosition?: (text: string) => void;
};

export function AIModelsSection({ onTitle, onPosition }: TitleProps = {}) {
  const { user } = useAuth();
  return user?.system_role === "admin" ? (
    <Screens key={user.id} onTitle={onTitle} onPosition={onPosition} />
  ) : null;
}

function Screens({ onTitle, onPosition }: TitleProps) {
  const { locale } = useI18n();
  const copy = modelSettingsCopy(locale);
  const { providerName } = useBranding();
  const client = useQueryClient();
  const { user } = useAuth();
  const layer = useAIModelsLayer(true);
  const editing = layer === "models" || layer === "replace";
  const query = useAIModels(editing || layer === "detail", true, true);
  const slow = useSlow(query.isFetching);
  const [changed, setChanged] = useState(false);
  const conflicted = useRef(false);
  const retry = useRef<HTMLButtonElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const opened = useRef(layer);
  const [selection, select] = useState<Selection>();
  const [adding, setAdding] = useState(false);
  const [removed, setRemoved] = useState(false);
  const keep =
    editing || layer === "detail" || layer === "check" || layer === "choose";
  const { refetch } = query;

  useEffect(() => {
    if (layer === "keys") void refetch();
    else setRemoved(false);
  }, [layer, refetch]);

  function showKey(key: Selection) {
    setChanged(false);
    select(key);
    openAIModelsLayer("detail");
  }

  // A key form a reload interrupted no longer knows its search: start over.
  const searching = useRef(false);
  useLayoutEffect(() => {
    const search = isSearchLayer(layer);
    if (search && !searching.current && layer !== "searchOffers")
      openSearchLayer("search");
    searching.current = search;
  }, [layer]);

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
  if (isSearchLayer(layer)) {
    body = (
      <WebSearch
        page={layer}
        open={openSearchLayer}
        onTitle={onTitle}
        onPosition={onPosition}
      />
    );
  } else if (!query.data || (query.isError && !keep)) {
    return query.isError ? (
      failed
    ) : (
      <p role="status" className="text-muted-foreground text-sm">
        {slow ? copy.load.slow : copy.load.loading}
      </p>
    );
  } else {
    const { models, keys, where, told } = query.data;
    const context: SourceContext = {
      copy,
      provider: providerName ?? null,
      keys: keys.keys,
      providers: models.model_providers,
      language: told ? locale : undefined,
    };
    const shared = {
      models,
      context,
      refresh,
      onAct: setChanged,
    };
    body =
      layer === "keys" || layer === "detail" || editing ? (
        <KeysList
          context={context}
          layer={layer}
          onTitle={onTitle}
          onRemoved={() => setRemoved(true)}
          clearAdded={() =>
            select((old) => (old?.added ? { id: old.id } : old))
          }
          refresh={refresh}
          onAct={setChanged}
          failed={query.isError}
          models={models}
          keys={keys}
          selection={layer !== "keys" ? selection : undefined}
          showKey={showKey}
          adding={adding}
        />
      ) : layer === "add" || layer === "check" || layer === "choose" ? (
        <AddKey
          layer={layer}
          language={context.language}
          modelProviders={where?.modelProviders}
          setAdding={setAdding}
          refresh={() => {
            void refresh();
            void client.invalidateQueries({
              queryKey: ["ai-models", user?.id],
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
        <DefaultModel {...shared} where={where} />
      ) : (
        <FirstScreen
          {...shared}
          where={where}
          told={told}
          onOpen={openAIModelsLayer}
          restricted={keys.provider_managed || !!keys.problem}
          replace={(id) => {
            openAIModelsLayer("keys");
            showKey({ id });
            openAIModelsLayer("replace");
          }}
        />
      );
  }

  // The pages of a key get theirs with the key's models.
  const missing =
    query.data?.told &&
    !query.data.where &&
    (!layer || layer === "default" || layer === "add" || layer === "check");
  return (
    <div
      ref={root}
      className={
        layer === "choose" ||
        layer === "check" ||
        editing ||
        layer === "searchAdd" ||
        layer === "searchReplace"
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
      {query.isError && query.data && keep && failed}
      {missing && !query.isError && (
        <Notice title={copy.companies.missing}>
          {!layer && <p>{copy.companies.onlyOff}</p>}
          <Button
            type="button"
            variant="outline"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            {query.isFetching ? copy.load.loading : copy.load.retry}
          </Button>
        </Notice>
      )}
      {removed && layer === "keys" && (
        <p role="status">{copy.company.removed}</p>
      )}
      {body}
    </div>
  );
}
