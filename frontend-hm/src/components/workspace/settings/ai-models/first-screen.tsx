"use client";

import { ChevronRightIcon } from "lucide-react";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type PropsWithChildren,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { dateText } from "@/core/agent-instances/dates";
import { AIModelsRefusal, switchModel } from "@/core/ai-models/api";
import { useSearchKeys, useSlow } from "@/core/ai-models/hooks";
import {
  keysLine,
  saidOnce,
  searchLine,
  sourceLine,
  switchQuestion,
  topSentence,
  type SourceContext,
} from "@/core/ai-models/source-line";
import type { AIModels, ModelRow } from "@/core/ai-models/types";
import { fillEntry } from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";

import { ServiceTile } from "../../connections/parts";
import { LowRow } from "../low-row";
import { providerName } from "../provider-keys-section";

import type { AIModelsLayer } from "./layer";
import { Question } from "./switch-question";

type Copy = SourceContext["copy"];
type NoticeProps = PropsWithChildren<{ title: string }>;
export function Notice({ title, children }: NoticeProps) {
  const id = useId();
  return (
    <div
      role="group"
      aria-labelledby={id}
      className="bg-warn-bg flex gap-3 rounded-lg p-4 text-sm"
    >
      <span
        aria-hidden="true"
        className="bg-warn mt-1.5 size-2 shrink-0 rounded-full"
      />
      <div className="min-w-0 space-y-2">
        <p id={id} className="font-semibold">
          {title}
        </p>
        {children}
      </div>
    </div>
  );
}

export const shownName = (row: ModelRow) => row.display_name ?? row.name;

export function refusalText(
  error: unknown,
  model: string,
  copy: Copy,
  failed: string,
): string {
  if (!(error instanceof AIModelsRefusal)) return copy.acts.unanswered;
  const text: Record<string, string> = {
    unavailable: copy.acts.unavailable,
    absent: copy.acts.gone,
    default: copy.isDefault.body,
    only_model: copy.last.body,
    off: copy.acts.switchedOff,
  };
  const entry =
    text[error.code] ?? (error.status === 503 ? copy.acts.unavailable : failed);
  return fillEntry(entry, { model });
}

export interface ScreenProps {
  models: AIModels;
  context: SourceContext;
  refresh: (conflict?: boolean) => Promise<AIModels | undefined>;
  onAct: (changed: boolean) => void;
}

export function useModelEdit<T extends HTMLElement>({
  models,
  context,
  refresh,
  onAct,
}: ScreenProps) {
  const [pending, setPending] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<{ name: string; text: string } | null>(
    null,
  );
  const controls = useRef(new Map<string, T>());
  const restore = useRef<string | null>(null);
  const asker = useRef<HTMLElement | null>(null);
  const slow = useSlow(pending !== null);
  useLayoutEffect(() => {
    if (!pending && restore.current) {
      controls.current.get(restore.current)?.focus();
      restore.current = null;
    }
  }, [pending]);

  function begin(row: ModelRow) {
    onAct(false);
    setRefusal(null);
    asker.current = controls.current.get(row.name) ?? null;
  }

  async function save(
    row: ModelRow,
    submit: () => Promise<void>,
    failed: string,
    confirmPrice?: (row: ModelRow) => void,
  ) {
    asker.current = null;
    setPending(row.name);
    let error: unknown;
    try {
      await submit();
    } catch (cause) {
      error = cause;
    }
    const code = error instanceof AIModelsRefusal ? error.code : null;
    const fresh = await refresh(code === "changed");
    const updated = fresh?.rows.find((item) => item.name === row.name);
    if (
      code === "company_pays" &&
      confirmPrice &&
      fresh?.default?.name === models.default?.name &&
      updated?.on &&
      !updated.default &&
      updated.asked[0]?.kind === "company"
    ) {
      begin(updated);
      confirmPrice(updated);
    } else if (code === "company_pays" && fresh) onAct(true);
    else if (code !== "changed") {
      if (error)
        setRefusal({
          name: row.name,
          text: refusalText(error, shownName(row), context.copy, failed),
        });
      restore.current = row.name;
    }
    setPending(null);
  }

  const control = (name: string) => (element: T | null) => {
    if (element) controls.current.set(name, element);
    else controls.current.delete(name);
  };
  return { begin, save, pending, slow, refusal, asker, control };
}

type Asking =
  | { kind: "off"; row: ModelRow; text: string }
  | { kind: "default" | "last"; row: ModelRow };

export function FirstScreen(
  props: ScreenProps & { onOpen: (layer: AIModelsLayer) => void },
) {
  const { models, context, onOpen } = props;
  const edit = useModelEdit<HTMLButtonElement>(props);
  const { pending, slow, refusal } = edit;
  const { locale } = useI18n();
  const copy = context.copy;
  const { search, retry } = useSearchKeys();
  const searchSlow = useSlow(search.isFetching);
  const searchSays = search.isError || searchSlow;
  const searchLead = useRef<HTMLButtonElement>(null);
  const [asking, setAsking] = useState<Asking | null>(null);
  const rows = models.rows;
  const chosen = rows.find((row) => row.name === models.default?.name);
  const defaultName = chosen ? shownName(chosen) : "";
  const said = saidOnce(rows, context);
  function stateOf(row: ModelRow): string | null {
    if (!row.on) {
      const day = dateText(row.switched_off?.at ?? null, locale);
      const by = row.switched_off?.by;
      return by
        ? fillEntry(copy.switchedOff, { person: by, day })
        : fillEntry(copy.switchedOffOn, { day });
    }
    if (!row.answering) return copy.silent;
    if (!models.keys.length || said.quiet.has(row.name)) return null;
    return sourceLine(row.asked, context);
  }

  function send(row: ModelRow, on: boolean) {
    setAsking(null);
    void edit.save(
      row,
      () => switchModel(row.name, on),
      on ? copy.acts.onFailed : copy.acts.offFailed,
    );
  }

  function toggle(row: ModelRow, on: boolean) {
    edit.begin(row);
    if (on) return send(row, true);
    if (models.switched_on <= 1) return setAsking({ kind: "last", row });
    if (row.default) return setAsking({ kind: "default", row });
    const text = switchQuestion(row, defaultName, copy);
    if (text) return setAsking({ kind: "off", row, text });
    void send(row, false);
  }

  const providerFill = { provider: context.provider ?? "" };
  const canAdd = !models.provider_keeps_keys && models.problem === null;
  const lead: { id: AIModelsLayer; label: string; state?: string }[] = [
    {
      id: "default",
      label: copy.lead.default,
      state: defaultName || copy.lead.none,
    },
    { id: "keys", label: copy.lead.keys, state: keysLine(models, context) },
    {
      id: "search",
      label: copy.lead.search,
      state: search.isError
        ? copy.load.searchFailed
        : searchSlow
          ? copy.load.slow
          : search.data
            ? searchLine(search.data.providers, providerName, copy)
            : copy.load.search,
    },
  ];

  return (
    <div className="space-y-5">
      {rows.length > 0 && (
        <p className="text-muted-foreground text-sm">
          {topSentence(
            {
              hasKey: models.keys.length > 0,
              provider: context.provider,
              notices: models.notices.length,
              silent: rows.some((row) => row.on && !row.answering),
              noneOn: models.switched_on === 0,
              searchSays,
            },
            copy,
          )}
        </p>
      )}
      {rows.length === 0 && (
        <Notice title={copy.noModel.title}>
          <p>
            {fillEntry(
              canAdd
                ? context.provider
                  ? copy.noModel.add
                  : copy.noModel.addUnnamed
                : context.provider
                  ? copy.noModel.ask
                  : copy.noModel.askUnnamed,
              providerFill,
            )}
          </p>
          {canAdd && (
            <Button
              type="button"
              data-lead="keys"
              onClick={() => onOpen("keys")}
            >
              {copy.noModel.button}
            </Button>
          )}
        </Notice>
      )}
      {rows.length > 0 && models.switched_on === 0 && (
        <Notice title={copy.noneOn.title}>
          <p>{copy.noneOn.body}</p>
        </Notice>
      )}
      {rows.length > 0 && (
        <section className="space-y-2" aria-labelledby="ai-models-list">
          <h2 id="ai-models-list" className="text-sm font-semibold">
            {copy.list}
          </h2>
          <p className="text-muted-foreground text-xs">{copy.listHelp}</p>
          {said.above && (
            <p className="text-muted-foreground text-xs">{said.above}</p>
          )}
          <ul>
            {rows.map((row) => {
              const name = shownName(row);
              return (
                <LowRow
                  key={row.name}
                  picture={
                    <ServiceTile
                      name={name}
                      picture={row.logo.picture}
                      letter={row.logo.letter}
                    />
                  }
                  name={name}
                  mark={
                    row.default && <Badge variant="outline">{copy.badge}</Badge>
                  }
                  state={stateOf(row)}
                  control={
                    <Switch
                      ref={edit.control(row.name)}
                      aria-label={name}
                      checked={row.on}
                      disabled={pending !== null}
                      onCheckedChange={(on) => toggle(row, on)}
                    />
                  }
                  warning={pending === row.name && slow ? copy.acts.slow : null}
                  refusal={refusal?.name === row.name ? refusal.text : null}
                />
              );
            })}
          </ul>
        </section>
      )}
      <ul className="border-border divide-border divide-y rounded-lg border">
        {lead
          .filter((item) => rows.length > 0 || item.id === "search")
          .map((item) => (
            <li key={item.id}>
              <button
                type="button"
                data-lead={item.id}
                ref={item.id === "search" ? searchLead : undefined}
                onClick={() => onOpen(item.id)}
                className="control-target hover:bg-muted focus-visible:outline-ring flex w-full items-center gap-3 px-4 py-3 text-left"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">
                    {item.label}
                  </span>
                  {item.state && (
                    <span className="text-muted-foreground block text-xs [overflow-wrap:anywhere]">
                      {item.state}
                    </span>
                  )}
                </span>
                <ChevronRightIcon
                  aria-hidden="true"
                  className="size-4 shrink-0"
                />
              </button>
              {item.id === "search" && searchSays && (
                <Button
                  type="button"
                  variant="outline"
                  className="mx-4 mb-3"
                  onClick={() => {
                    searchLead.current?.focus();
                    void retry();
                  }}
                >
                  {copy.load.retry}
                </Button>
              )}
            </li>
          ))}
      </ul>
      {asking && (
        <Question
          title={fillEntry(
            asking.kind === "off"
              ? copy.off.title
              : asking.kind === "default"
                ? copy.isDefault.title
                : copy.last.title,
            { model: shownName(asking.row) },
          )}
          body={
            asking.kind === "off"
              ? asking.text
              : asking.kind === "default"
                ? copy.isDefault.body
                : fillEntry(copy.last.body, { model: shownName(asking.row) })
          }
          confirm={
            asking.kind === "off"
              ? copy.off.confirm
              : asking.kind === "default"
                ? copy.lead.default
                : undefined
          }
          onConfirm={() => {
            if (asking.kind === "off") void send(asking.row, false);
            else {
              setAsking(null);
              onOpen("default");
            }
          }}
          onClose={() => setAsking(null)}
          returnFocus={edit.asker}
        />
      )}
    </div>
  );
}
