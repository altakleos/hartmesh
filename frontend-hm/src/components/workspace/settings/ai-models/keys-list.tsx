import { ChevronRightIcon } from "lucide-react";
import { type ReactNode, useLayoutEffect } from "react";

import { Button } from "@/components/ui/button";
import { dateText } from "@/core/agent-instances/dates";
import { keyNamedText } from "@/core/ai-models/companies";
import { hostOf } from "@/core/ai-models/source-line";
import type {
  AIModels,
  Company,
  CompanyKeys,
  ModelProvider,
} from "@/core/ai-models/types";
import { fill } from "@/core/connections/presentation";
import { useBranding } from "@/core/features/hooks";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";

import { ServiceTile } from "../../connections/parts";
import { LowRow } from "../low-row";
import { closeSettingsLayers } from "../settings-dialog-store";

import { modelSettingsCopy } from "./copy";
import type { ScreenProps } from "./first-screen";
import { KeyScreen } from "./key-screen";
import { openAIModelsLayer } from "./layer";

export interface Selection {
  id: string;
  added?: { newNames: string[]; shared: boolean; companies?: Company[] };
}

export function useKeyCopy() {
  const { t, locale } = useI18n();
  const { company: copy, companies } = modelSettingsCopy(locale);
  const { providerName } = useBranding();
  return {
    copy,
    words: { copy: companies, locale },
    t,
    locale,
    provider: providerName ?? copy.fallback,
    subject: providerName ?? copy.unnamed,
  };
}

export function KeyRow({
  entry,
  title,
  state,
  open,
}: {
  entry: ModelProvider;
  title?: string;
  state?: ReactNode;
  open?: () => void;
}) {
  const label = title ?? entry.name;
  const details = (
    <span>
      {label}
      {state && (
        <span className="text-muted-foreground block text-xs font-normal">
          {state}
        </span>
      )}
    </span>
  );
  return (
    <LowRow
      picture={
        entry.letter === "+" ? (
          <span
            aria-hidden
            className="grid size-9 place-items-center rounded-lg border text-[18px] leading-[calc(1.75/1.125)]"
          >
            +
          </span>
        ) : (
          <ServiceTile
            name={entry.name}
            picture={entry.picture}
            letter={entry.letter}
          />
        )
      }
      name={
        open ? (
          <button
            type="button"
            className="min-h-[var(--control-target-size)] min-w-[var(--control-target-size)] text-start after:absolute after:inset-0 after:z-10"
            onClick={open}
          >
            {details}
          </button>
        ) : (
          details
        )
      }
      control={open && <ChevronRightIcon aria-hidden className="size-4" />}
    />
  );
}

export const rows =
  "divide-border bg-surface rounded-lg border px-3 [&>li]:relative";

export function KeysList({
  models,
  keys,
  selection,
  showKey,
  adding,
  layer,
  onTitle,
  ...actions
}: Pick<ScreenProps, "refresh" | "onAct" | "context"> & {
  layer: "keys" | "detail" | "models" | "replace";
  onTitle?: (name?: string) => void;
  failed: boolean;
  onRemoved: () => void;
  clearAdded: () => void;
  models: AIModels;
  keys: CompanyKeys;
  selection?: Selection;
  showKey: (item: Selection) => void;
  adding: boolean;
}) {
  const { copy, words, t, provider, subject, locale } = useKeyCopy();
  const managed = keys.provider_managed || models.provider_keeps_keys;
  const restricted = managed || Boolean(keys.problem ?? models.problem);
  const selected = keys.keys.find((k) => k.id === selection?.id);
  const { signal } = useFileActionLifetime();
  const missing = layer !== "keys" && !selected && !selection?.added;
  useLayoutEffect(() => {
    if (missing)
      closeSettingsLayers(() => {
        if (!signal.aborted) openAIModelsLayer("keys");
      });
  }, [missing, signal]);
  const added = selected && layer === "detail" && selection?.added;
  const named = added && keyNamedText(added.companies, words);
  const name = selected?.provider
    ? models.model_providers[selected.provider]?.name
    : hostOf(selected?.address ?? null);
  const title = selected
    ? fill(copy.field, { name: name ?? copy.custom })
    : undefined;
  useLayoutEffect(() => {
    onTitle?.(title);
    return () => onTitle?.();
  }, [onTitle, title]);
  const items = selected ? [selected] : keys.keys;
  if (missing) return null;
  return (
    <div
      className={
        layer === "models" || layer === "replace"
          ? "flex min-h-0 flex-1 flex-col gap-3 text-sm [overflow-wrap:anywhere]"
          : "space-y-4 text-sm [overflow-wrap:anywhere]"
      }
    >
      {added && (
        <div className="bg-accent space-y-2 rounded-lg p-3">
          <div role="status" className="font-semibold">
            <p>{copy.added}</p>
            {added.newNames.length > 0 && (
              <p>
                {fill(copy.now, {
                  models: new Intl.ListFormat(locale).format(added.newNames),
                })}
              </p>
            )}
            {added.shared && (
              <p>
                {fill(selected.first ? copy.nowFirst : copy.nowBackup, {
                  provider,
                })}
              </p>
            )}
            {named && <p>{named}</p>}
          </div>
          <Button variant="outline" onClick={() => closeSettingsLayers()}>
            {copy.back}
          </Button>
        </div>
      )}
      {!managed && !selected && <p>{copy.intro}</p>}
      {!selected && items.length > 0 && (
        <ul className={rows}>
          {items.map((item) => {
            const n = item.models?.length;
            const state = models.keys.find((k) => k.id === item.id)?.state;
            const entry = (item.provider
              ? models.model_providers[item.provider]
              : null) ?? {
              name: hostOf(item.address) ?? copy.custom,
              letter: "",
              picture: null,
            };
            const title = fill(item.last_four ? copy.four : copy.short, {
              name: entry.name,
              four: item.last_four ?? "",
              day: dateText(item.added_at ?? null, locale),
            });
            const message =
              n === 0
                ? copy.state.unused
                : item.address_changed
                  ? restricted
                    ? copy.changedManaged
                    : copy.changed
                  : item.readable === false || state === "needs_replacing"
                    ? restricted
                      ? copy.unreadable
                      : copy.state.needs_replacing
                    : state
                      ? copy.state[state]
                      : t.aiModels.load.failed;
            return (
              <KeyRow
                key={item.id}
                entry={entry}
                title={title}
                open={() => showKey({ id: item.id })}
                state={
                  <>
                    <span
                      className={state === "working" ? "text-ok" : "text-warn"}
                    >
                      {fill(message, { provider })}
                    </span>
                    {n !== undefined && n > 0 && (
                      <> · {n === 1 ? copy.single : fill(copy.count, { n })}</>
                    )}
                  </>
                }
              />
            );
          })}
        </ul>
      )}
      {selected ? (
        selected.version !== undefined &&
        selected.models &&
        layer !== "keys" ? (
          <KeyScreen
            key={selected.id}
            item={{
              ...selected,
              version: selected.version,
              models: selected.models,
            }}
            name={name ?? copy.custom}
            models={models}
            restricted={restricted}
            layer={layer}
            {...actions}
          />
        ) : (
          <p role="alert">{t.aiModels.load.failed}</p>
        )
      ) : (
        <>
          {adding && <p role="status">{copy.pending}</p>}
          {!managed && !items.length && models.rows.length > 0 && (
            <p className="text-muted-foreground">
              {fill(copy.optional, { provider })}
            </p>
          )}
          {restricted ? (
            <p className={managed ? "bg-accent rounded-lg p-3" : undefined}>
              {fill(managed ? copy.managed : copy.secret, {
                name: subject,
                provider,
              })}
            </p>
          ) : (
            <>
              <Button
                className="w-full"
                variant={items.length ? "outline" : "default"}
                disabled={adding}
                onClick={() => openAIModelsLayer("add")}
              >
                {t.aiModels.noModel.button}
              </Button>
            </>
          )}
        </>
      )}
    </div>
  );
}
