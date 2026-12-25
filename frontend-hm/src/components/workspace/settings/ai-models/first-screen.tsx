"use client";

import { ChevronRightIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { dateText } from "@/core/agent-instances/dates";
import { AIModelsRefusal, switchModel } from "@/core/ai-models/api";
import {
  besideHelp,
  besideText,
  doneText,
  dropsText,
  rowLine,
} from "@/core/ai-models/companies";
import { useSlow } from "@/core/ai-models/hooks";
import {
  keysLine,
  saidOnce,
  sourceLine,
  switchQuestion,
  topSentence,
  type SourceContext,
} from "@/core/ai-models/source-line";
import type { AIModels, Company, ModelRow } from "@/core/ai-models/types";
import type { Where } from "@/core/ai-models/where";
import { fillEntry } from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";

import { ServiceTile } from "../../connections/parts";
import { LowRow } from "../low-row";
import { openWhoCanSee } from "../who-can-see";

import type { AIModelsLayer } from "./layer";
import { ModelDetails, SwitchOnQuestion } from "./model-details";
import { Notice } from "./notice";
import { Notices } from "./notices";
import { Question } from "./switch-question";
import { useSearchLead } from "./web-search-status";

type Copy = SourceContext["copy"];
export { Notice };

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
    again: {
      company_pays?: (row: ModelRow) => void;
      new_companies?: (row: ModelRow, companies: Company[]) => void;
    } = {},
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
      again.company_pays &&
      fresh?.default?.name === models.default?.name &&
      updated?.on &&
      !updated.default &&
      updated.asked[0]?.kind === "company"
    ) {
      begin(updated);
      again.company_pays(updated);
    } else if (
      code === "new_companies" &&
      error instanceof AIModelsRefusal &&
      updated &&
      !updated.on
    ) {
      begin(updated);
      again.new_companies?.(updated, error.companies);
    } else if ((code === "company_pays" || code === "new_companies") && fresh)
      onAct(true);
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
  /** *again*: the server knew of another company than the question before. */
  | { kind: "on"; row: ModelRow; added: Company[]; again?: boolean }
  | { kind: "about"; row: ModelRow }
  | { kind: "default" | "last"; row: ModelRow };

type Heading = NonNullable<ModelRow["good_for"]> | "others";

export function FirstScreen(
  props: ScreenProps & {
    /** Whether the server tells where the text goes. */
    told: boolean;
    /** Null: it doesn't, or it can't be read now. */
    where: Where | null;
    onOpen: (layer: AIModelsLayer) => void;
    restricted: boolean;
    replace: (id: string) => void;
  },
) {
  const { models, context, onOpen, told, where } = props;
  const edit = useModelEdit<HTMLButtonElement>(props);
  const { pending, slow, refusal } = edit;
  const { locale, t } = useI18n();
  const copy = context.copy;
  const words = { copy: copy.companies, locale };
  const about = useRef<HTMLElement | null>(null);
  const search = useSearchLead();
  const searchSays = search.warning || !!search.retry;
  const searchLead = useRef<HTMLButtonElement>(null);
  const [asking, setAsking] = useState<Asking | null>(null);
  const rows = models.rows;
  const chosen = rows.find((row) => row.name === models.default?.name);
  const defaultName = chosen ? shownName(chosen) : "";
  const said = saidOnce(rows, context, told ? copy.companies.above : undefined);
  const modelOf = (row: ModelRow) => where?.models.get(row.name) ?? null;
  const costOf = (row: ModelRow) =>
    besideText(modelOf(row)?.cost ?? null, row.default, words);
  const help =
    where && rows.some(costOf) ? besideHelp(where, words) : copy.listHelp;
  const headings = t.chatOptions.headings;
  const groups = new Map<Heading, ModelRow[]>();
  for (const row of rows) {
    const heading = (told ? row.good_for : null) ?? "others";
    groups.set(heading, [...(groups.get(heading) ?? []), row]);
  }
  function stateOf(row: ModelRow): string | null {
    if (row.on && !row.answering) return copy.silent;
    const model = modelOf(row);
    const goes = model && rowLine(model, words);
    if (!row.on) {
      if (goes) return goes;
      // Nobody did it: the list has it start so.
      if (!row.switched_off) return null;
      const day = dateText(row.switched_off?.at ?? null, locale);
      const by = row.switched_off?.by;
      return by
        ? fillEntry(copy.switchedOff, { person: by, day })
        : fillEntry(copy.switchedOffOn, { day });
    }
    const source =
      !models.keys.length || said.quiet.has(row.name)
        ? null
        : sourceLine(row.asked, context);
    return [goes, source].filter(Boolean).join(" · ") || null;
  }

  function send(row: ModelRow, on: boolean, shown: Company[] = []) {
    setAsking(null);
    void edit.save(
      row,
      async () => {
        const changed = await switchModel(
          row.name,
          on,
          locale,
          told ? shown : null,
        );
        if (told) toast.success(doneText(shownName(row), on, changed, words));
      },
      on ? copy.acts.onFailed : copy.acts.offFailed,
      {
        new_companies: (updated, added) =>
          setAsking({
            kind: "on",
            row: updated,
            added,
            again: true,
          }),
      },
    );
  }

  function toggle(row: ModelRow, on: boolean) {
    edit.begin(row);
    if (on) {
      const added = modelOf(row)?.adds ?? [];
      return added.length
        ? setAsking({ kind: "on", row, added })
        : send(row, true);
    }
    if (models.switched_on <= 1) return setAsking({ kind: "last", row });
    if (row.default) return setAsking({ kind: "default", row });
    const text = switchQuestion(row, defaultName, copy);
    if (text) return setAsking({ kind: "off", row, text });
    void send(row, false);
  }

  const providerFill = { provider: context.provider ?? "" };
  const canAdd =
    !props.restricted && !models.provider_keeps_keys && models.problem === null;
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
      state: search.text,
    },
  ];

  function item(row: ModelRow) {
    const name = shownName(row);
    const cost = costOf(row);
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
        name={
          where ? (
            <button
              type="button"
              aria-haspopup="dialog"
              aria-label={fillEntry(copy.companies.about, { model: name })}
              // The target reaches over the row's height; the row stays low.
              className="relative text-start underline underline-offset-4 after:absolute after:-inset-y-[12px] after:left-1/2 after:w-full after:min-w-[44px] after:-translate-x-1/2"
              onClick={(event) => {
                about.current = event.currentTarget;
                setAsking({ kind: "about", row });
              }}
            >
              {name}
            </button>
          ) : (
            name
          )
        }
        mark={
          <>
            {row.default && <Badge variant="outline">{copy.badge}</Badge>}
            {/* On the name's line, next to the switch: the companies below
                keep the whole width. */}
            {cost && (
              <span className="text-muted-foreground ms-auto text-xs whitespace-nowrap tabular-nums">
                <span aria-hidden="true">{cost.shown}</span>
                <span className="sr-only">{cost.spoken}</span>
              </span>
            )}
          </>
        }
        state={stateOf(row)}
        control={
          <Switch
            ref={edit.control(row.name)}
            aria-label={name}
            checked={row.on}
            // Nobody could say whom switching it on brings in.
            disabled={pending !== null || (told && !where && !row.on)}
            onCheckedChange={(on) => toggle(row, on)}
          />
        }
        warning={pending === row.name && slow ? copy.acts.slow : null}
        refusal={refusal?.name === row.name ? refusal.text : null}
      />
    );
  }

  function question(asked: Asking) {
    const { row } = asked;
    const name = shownName(row);
    const onClose = () => setAsking(null);
    const model = modelOf(row);
    if (asked.kind === "about" || asked.kind === "on") {
      // A model that has gone while its window stood open takes it along.
      if (!model) return null;
      const budget = where?.budget ?? false;
      const shared = { name, model, defaultName, budget, words, onClose };
      if (asked.kind === "about")
        return <ModelDetails {...shared} row={row} returnFocus={about} />;
      const { added, again } = asked;
      return (
        <SwitchOnQuestion
          {...shared}
          added={added}
          note={again && copy.changed}
          onConfirm={() => send(row, true, added)}
          returnFocus={edit.asker}
        />
      );
    }
    const { title, body, confirm } = {
      off: { ...copy.off, body: "" },
      default: { ...copy.isDefault, confirm: copy.lead.default },
      last: { ...copy.last, confirm: undefined },
    }[asked.kind];
    const drops =
      model && asked.kind === "off" && dropsText(model.drops, words);
    return (
      <Question
        title={fillEntry(title, { model: name })}
        body={
          asked.kind === "off" ? (
            <>
              <span className="block">{asked.text}</span>
              {drops && <span className="mt-2 block">{drops}</span>}
            </>
          ) : (
            fillEntry(body, { model: name })
          )
        }
        confirm={confirm}
        onConfirm={() => {
          if (asked.kind === "off") return send(row, false);
          setAsking(null);
          onOpen("default");
        }}
        onClose={onClose}
        returnFocus={edit.asker}
      />
    );
  }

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
              placesOpen: !!where && !where.everyCountryKnown,
            },
            copy,
          )}
        </p>
      )}
      {rows.length > 0 && where?.included && (
        <p className="text-muted-foreground text-sm">{where.included}</p>
      )}
      <Notices {...props} restricted={!canAdd} />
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
            <Button type="button" data-lead="add" onClick={() => onOpen("add")}>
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
          <p className="text-muted-foreground text-xs">
            {help
              .split("**")
              .map((text, n) => (n % 2 ? <b key={n}>{text}</b> : text))}
          </p>
          {said.above && (
            <p className="text-muted-foreground text-xs">{said.above}</p>
          )}
          {[...groups].map(([heading, group]) => (
            <div key={heading}>
              {groups.size > 1 && (
                <h3
                  id={`ai-models-${heading}`}
                  className="text-muted-foreground pt-2 text-xs font-semibold"
                >
                  {headings[heading]}
                </h3>
              )}
              <ul
                aria-labelledby={
                  groups.size > 1 ? `ai-models-${heading}` : undefined
                }
              >
                {group.map(item)}
              </ul>
            </div>
          ))}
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
                      {item.id === "search" && search.warning && (
                        <span
                          aria-hidden
                          className="bg-warn me-1 inline-block size-2 rounded-full"
                        />
                      )}
                      {item.state}
                    </span>
                  )}
                </span>
                <ChevronRightIcon
                  aria-hidden="true"
                  className="size-4 shrink-0"
                />
              </button>
              {item.id === "search" && search.retry && (
                <Button
                  type="button"
                  variant="outline"
                  className="mx-4 mb-3"
                  onClick={() => {
                    searchLead.current?.focus();
                    void search.retry?.();
                  }}
                >
                  {copy.load.retry}
                </Button>
              )}
            </li>
          ))}
      </ul>
      {told && (
        <ul className="border-border rounded-lg border">
          <li>
            <button
              type="button"
              data-lead="who"
              onClick={(event) => openWhoCanSee(event.currentTarget, "models")}
              className="control-target hover:bg-muted focus-visible:outline-ring flex w-full items-center gap-3 px-4 py-3 text-left"
            >
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">
                  {copy.companies.who.title}
                </span>
                <span className="text-muted-foreground block text-xs">
                  {copy.companies.who.state}
                </span>
              </span>
              <ChevronRightIcon
                aria-hidden="true"
                className="size-4 shrink-0"
              />
            </button>
          </li>
        </ul>
      )}
      {asking && question(asking)}
    </div>
  );
}
