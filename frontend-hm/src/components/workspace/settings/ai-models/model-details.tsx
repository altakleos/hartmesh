import type { ReactNode, RefObject } from "react";

import { dateText } from "@/core/agent-instances/dates";
import {
  bringsText,
  type CompaniesCopy,
  costText,
  goesSentence,
  known,
  type Words,
} from "@/core/ai-models/companies";
import type { Company, ModelRow } from "@/core/ai-models/types";
import type { ModelWhere } from "@/core/ai-models/where";
import { fillEntry } from "@/core/connections/presentation";

import { CompanyFacts } from "./company-facts";
import { Question } from "./switch-question";

type Asked = {
  row: ModelRow;
  /** The model's name as people read it. */
  name: string;
  model: ModelWhere;
  /** The default's, in the same way. */
  defaultName: string;
  /** What it costs comes out of a budget. */
  budget: boolean;
  words: Words;
  onClose: () => void;
  returnFocus: RefObject<HTMLElement | null>;
};

function offText(
  { on, switched_off: off }: ModelRow,
  copy: CompaniesCopy,
  locale: string,
): string | null {
  if (on) return null;
  if (!off) return copy.goes.off;
  const day = dateText(off.at, locale);
  return off.by
    ? fillEntry(copy.goes.offBy, { person: off.by, day })
    : fillEntry(copy.goes.offOn, { day });
}

/** Recipients and relative price of one model. */
export function ModelDetails({
  row,
  name,
  model,
  defaultName,
  budget,
  words,
  ...question
}: Asked) {
  const { copy, locale } = words;
  const cost = costText(model.cost, defaultName, words, budget);
  return (
    <Question
      title={name}
      body={[
        goesSentence(model, words),
        offText(row, copy, locale),
        model.makerLeftOut && copy.goes.maker,
      ]
        .filter(Boolean)
        .join(locale === "zh-CN" ? "" : " ")}
      {...question}
    >
      <CompanyFacts companies={known(model.ways, copy)} words={words} />
      {row.default ? (
        <p>{copy.goes.default}</p>
      ) : (
        cost && (
          <p>
            {cost.text}
            {cost.prices && (
              <span className="text-muted-foreground text-xs">
                {" "}
                {cost.prices}
              </span>
            )}
          </p>
        )
      )}
    </Question>
  );
}

/** Before a switch lets companies get everybody's chats that got none until now. */
export function SwitchOnQuestion({
  name,
  model,
  added,
  defaultName,
  budget,
  words,
  note,
  ...question
}: Omit<Asked, "row"> & {
  added: Company[];
  /** Why the question stands there again. */
  note?: ReactNode;
  onConfirm: () => void;
}) {
  const { copy, locale } = words;
  const cost = costText(model.cost, defaultName, words, budget);
  return (
    <Question
      title={fillEntry(copy.on.title, { model: name })}
      confirm={copy.on.confirm}
      body={
        <>
          {note && <span className="mb-2 block">{note}</span>}
          <strong>{bringsText(model.ways, added, words)}</strong>
          {locale === "zh-CN" ? "" : " "}
          {copy.on.rest}
        </>
      }
      {...question}
    >
      <CompanyFacts
        companies={known(model.ways, copy, added)}
        words={words}
        dated={false}
      />
      {cost && <p>{cost.text}</p>}
    </Question>
  );
}
