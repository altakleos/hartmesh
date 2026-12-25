"use client";

import { useState } from "react";

import { chooseDefault } from "@/core/ai-models/api";
import { costText, isCostly } from "@/core/ai-models/companies";
import { firstKeyProvider, sourceLine } from "@/core/ai-models/source-line";
import type { ModelRow } from "@/core/ai-models/types";
import type { Where } from "@/core/ai-models/where";
import { fillEntry } from "@/core/connections/presentation";
import { useI18n } from "@/core/i18n/hooks";

import {
  Notice,
  type ScreenProps,
  shownName,
  useModelEdit,
} from "./first-screen";
import { Question } from "./switch-question";

type Prompt = { row: ModelRow; from?: string | null };
const paid = (row: ModelRow) => row.asked[0]?.kind === "company";

export function DefaultModel(props: ScreenProps & { where: Where | null }) {
  const { models, context, where } = props;
  const { locale } = useI18n();
  const copy = context.copy;
  const edit = useModelEdit<HTMLInputElement>(props);
  const [prompt, setPrompt] = useState<Prompt | null>(null);
  const asking = prompt?.row;
  const rows = models.rows.filter((row) => row.on);
  const chosen = models.default;
  const named = (name: string | null) => {
    const row = models.rows.find((item) => item.name === name);
    return row ? shownName(row) : (name ?? "");
  };

  const costOf = (row: ModelRow) => where?.models.get(row.name)?.cost ?? null;
  // One question, never two: who pays says already what it costs.
  const cost =
    asking && !paid(asking)
      ? costText(
          costOf(asking),
          named(chosen?.name ?? null),
          { copy: copy.companies, locale },
          where?.budget ?? false,
        )
      : null;

  function ask(row: ModelRow) {
    setPrompt({ row, from: chosen?.name });
  }

  function send(row: ModelRow, companyPays: boolean) {
    edit.asker.current = null;
    setPrompt(null);
    if (prompt && (prompt.from !== chosen?.name || !rows.includes(row)))
      return void props.refresh(true);
    void edit.save(
      row,
      () => chooseDefault(row.name, chosen?.name ?? null, companyPays),
      copy.acts.defaultFailed,
      { company_pays: ask },
    );
  }

  function choose(row: ModelRow) {
    if (row.default || edit.pending !== null) return;
    edit.begin(row);
    if (paid(row) || isCostly(costOf(row))) ask(row);
    else void send(row, false);
  }

  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-sm">
        {copy.defaultScreen.intro}
      </p>
      {chosen?.name && !chosen.answering && (
        <Notice
          title={fillEntry(copy.defaultScreen.silent, {
            model: named(chosen.name),
          })}
        >
          <p>
            {chosen.answered_by
              ? fillEntry(copy.defaultScreen.standIn, {
                  model: named(chosen.answered_by),
                })
              : copy.defaultScreen.nobody}
          </p>
        </Notice>
      )}
      <fieldset>
        <legend className="sr-only">{copy.lead.default}</legend>
        <ul className="border-border divide-border divide-y rounded-lg border">
          {rows.map((row) => (
            <li key={row.name} className="px-4 py-3">
              <label className="flex items-start gap-3">
                <input
                  type="radio"
                  name="ai-models-default"
                  ref={edit.control(row.name)}
                  checked={row.default}
                  disabled={edit.pending !== null}
                  onChange={() => choose(row)}
                />
                <span className="min-w-0">
                  <bdi className="block text-sm font-medium [overflow-wrap:anywhere]">
                    {shownName(row)}
                  </bdi>
                  <span className="text-muted-foreground block text-xs [overflow-wrap:anywhere]">
                    {sourceLine(row.asked, context)}
                  </span>
                  {!row.answering && (
                    <span className="text-muted-foreground block text-xs">
                      {copy.silent}
                    </span>
                  )}
                </span>
              </label>
              {edit.pending === row.name && edit.slow && (
                <p className="text-warn mt-1 text-sm">{copy.acts.slow}</p>
              )}
              {edit.refusal?.name === row.name && (
                <p role="alert" className="text-bad mt-1 text-sm">
                  {edit.refusal.text}
                </p>
              )}
            </li>
          ))}
        </ul>
      </fieldset>
      {asking && (
        <Question
          title={fillEntry(copy.pays.title, { model: shownName(asking) })}
          body={
            paid(asking)
              ? fillEntry(copy.pays.body, {
                  model: shownName(asking),
                  modelProvider: firstKeyProvider(asking.asked, context) ?? "",
                })
              : copy.companies.dear
          }
          confirm={copy.pays.confirm}
          onConfirm={() => void send(asking, paid(asking))}
          onClose={() => setPrompt(null)}
          returnFocus={edit.asker}
        >
          {cost && <p>{cost.text}</p>}
        </Question>
      )}
    </div>
  );
}
