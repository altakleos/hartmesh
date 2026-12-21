import type { RefObject } from "react";

import { fill } from "@/core/connections/presentation";

import { shownName } from "./first-screen";
import { hasProvider, usesKey, type Details } from "./key-screen";
import { useKeyCopy } from "./keys-list";
import { openAIModelsLayer } from "./layer";
import { Question } from "./switch-question";

export function RemovalQuestion({
  models,
  item,
  name,
  focus,
  close,
  confirm,
}: Details & {
  focus: RefObject<HTMLElement | null>;
  close: () => void;
  confirm: (last: boolean) => void;
}) {
  const { copy, provider, locale, t } = useKeyCopy();
  const active = models.rows.filter((r) => r.on);
  const leaving = active.filter(
    (r) => r.asked.length === 1 && usesKey(r, item),
  );
  const remaining = active.filter((r) => !leaving.includes(r));
  const stay = remaining.filter((r) => usesKey(r, item));
  const last = !!leaving.length && !remaining.length;
  const held = leaving.find((r) => r.default);
  if (held && !last)
    return (
      <Question
        returnFocus={focus}
        title={copy.defaultTitle}
        body={fill(copy.held, { model: shownName(held) })}
        confirm={t.aiModels.lead.default}
        onClose={close}
        onConfirm={() => {
          close();
          openAIModelsLayer("default");
        }}
      />
    );
  const unavailable = new Set(
    models.notices.flatMap((note) =>
      note.key?.kind === "provider"
        ? (note.meanwhile
            ?.filter(
              (m) =>
                m.through?.kind === "company" &&
                m.through.key === item.id &&
                note.models?.includes(m.model),
            )
            .map((m) => m.model) ?? [])
        : [],
    ),
  );
  const outage =
    remaining.length > 0 &&
    remaining.every(
      (r) =>
        unavailable.has(r.name) &&
        hasProvider(r) &&
        r.asked.every((s) => s.kind === "provider" || s.key === item.id),
    );
  const n = models.keys.find((k) => k.id === item.id)?.people_last_30_days ?? 0;
  const chosen = !outage && remaining.find((r) => r.default);
  const list = (names: string[]) => new Intl.ListFormat(locale).format(names);
  return (
    <Question
      title={fill(copy.removeTitle, { name })}
      body={
        <>
          {last && <strong className="block">{copy.last}</strong>}
          {outage && (
            <strong className="block">{fill(copy.outage, { provider })}</strong>
          )}
          {!!leaving.length && (
            <span className="block">
              {fill(copy.leave, { models: list(leaving.map(shownName)) })}
            </span>
          )}
          <span className="block">
            {chosen && leaving.length > 0
              ? fill(n === 1 ? copy.person : copy.people, {
                  n,
                  model: shownName(chosen),
                })
              : fill(n === 1 ? copy.usedOnce : copy.used, { n })}
          </span>
          {!outage && !!stay.length && (
            <span className="block">
              {fill(copy.stay, { models: list(stay.map(shownName)) })}
            </span>
          )}
          <span className="mt-3 block">{copy.deleted}</span>
          <span className="mt-3 block">
            {fill(copy.accountAfter, { name })}
          </span>
        </>
      }
      destructive
      confirm={copy.confirm}
      onConfirm={() => confirm(last)}
      onClose={close}
      returnFocus={focus}
    />
  );
}
