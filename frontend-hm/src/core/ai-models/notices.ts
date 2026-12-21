import { fillEntry, valueIn } from "@/core/connections/presentation";
import type { Translations } from "@/core/i18n/locales/types";

import { keyFacts, type SourceContext } from "./source-line";
import type { AIModels, ModelNotice } from "./types";

export function byStart(items: ModelNotice[]) {
  const time = (item: ModelNotice) =>
    item.since ? Date.parse(item.since) : Infinity;
  return [...items].sort((a, b) => time(a) - time(b));
}

export function noticeText(
  notice: ModelNotice,
  rows: AIModels["rows"],
  context: Omit<SourceContext, "copy"> & {
    copy: Translations["aiModels"];
  },
  locale: string,
) {
  const { copy } = context;
  const words = copy.notices;
  const provider = context.provider ?? copy.company.fallback;
  const { kind, key } = notice;
  const company = key?.kind === "company";
  const facts = (id?: string, source?: string | null) =>
    keyFacts(
      { kind: "company", key: id ?? "", model_provider: source ?? null },
      context,
    );
  const { name, four } = facts(key?.id, key?.model_provider);
  const names = notice.models ?? [];
  const label = (id: string) => {
    const row = rows.find((r) => r.name === id);
    return row?.display_name ?? row?.name;
  };
  const list = (ids: string[]) =>
    new Intl.ListFormat(locale).format(ids.map((id) => label(id) ?? id));
  const models = list(names);
  const some = rows.some(
    (row) =>
      row.on &&
      row.asked.some((a) => a.kind === "provider") &&
      !names.includes(row.name),
  );
  const args = {
    provider,
    name: name || copy.company.custom,
    four: four ?? "",
    models,
    model: models,
  };
  const say = (entry: string) => fillEntry(entry, args);

  function heading() {
    switch (kind) {
      case "company_key_limit":
        return four ? words.limitFour : words.limit;
      case "company_key_refused":
        return four ? words.refusedFour : words.refused;
      case "company_key_moved":
      case "company_key_unreadable":
        return four ? copy.company.four : copy.company.field;
      case "provider_key_limit":
        return some ? words.someSpent : words.spent;
      case "provider_key_unanswered":
        return some ? words.someDown : words.down;
      case "default_unanswered":
        return copy.defaultScreen.silent;
      case "model_gone":
        return company ? words.gone : words.withdrawn;
      case "unknown_refusal":
        return company
          ? four
            ? words.unknownFour
            : words.unknown
          : words.unknownHost;
      default:
        return words.general;
    }
  }
  function checked(time: string) {
    const entry =
      valueIn(
        {
          company_key_limit: words.stillLimit,
          provider_key_limit: words.stillLimit,
          company_key_refused: words.stillRefused,
          unknown_refusal: words.stillUnknown,
          model_gone: words.stillGone,
          company_key_moved: words.stillBroken,
          company_key_unreadable: words.stillBroken,
        },
        kind,
      ) ?? words.stillSilent;
    return fillEntry(entry, { time });
  }
  const clock = (d: Date) =>
    d.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  function since() {
    const nobody = notice.nobody_can_reply;
    const date = new Date(notice.since ?? NaN);
    if (!Number.isFinite(date.getTime()))
      return nobody ? copy.defaultScreen.nobody : null;
    const today = date.toDateString() === new Date().toDateString();
    return fillEntry(
      nobody
        ? today
          ? words.nobodyToday
          : words.nobodyEarlier
        : today
          ? words.today
          : words.earlier,
      {
        time: clock(date),
        day: date.toLocaleDateString(locale, {
          month: "short",
          day: "numeric",
        }),
      },
    );
  }
  function meanwhile() {
    if (notice.nobody_can_reply || kind === "unknown_refusal") return [];
    const groups = new Map<
      string,
      { category: string; destination: string; ids: string[] }
    >();
    for (const { model, answered_by: answer, through } of notice.meanwhile ??
      []) {
      let category = "host",
        destination = "";
      if (!answer) category = "silent";
      else if (answer !== model) {
        category = "other";
        destination = label(answer) ?? answer;
      } else if (through?.kind === "company") {
        category = "own";
        destination = facts(through.key, through.model_provider).name;
      } else if (
        company &&
        rows.find((row) => row.name === model)?.asked[0]?.kind === "provider"
      ) {
        category = "backup";
      }
      const group = category + ":" + destination;
      const existing = groups.get(group);
      if (existing) existing.ids.push(model);
      else groups.set(group, { category, destination, ids: [model] });
    }
    return [...groups.values()].map(({ category, destination, ids }) => {
      if (category === "backup") return say(words.backup);
      const single = groups.size === 1;
      const entry =
        category === "silent"
          ? words.silent
          : category === "other"
            ? kind === "default_unanswered"
              ? words.standIn
              : words.other
            : category === "own"
              ? single
                ? words.keyAnswers
                : words.keyModels
              : single
                ? words.hostAnswers
                : words.hostModels;
      return fillEntry(entry, {
        provider,
        name: destination || copy.company.custom,
        models: list(ids),
        model: destination,
      });
    });
  }
  const template = heading();
  const title = say(template);
  return {
    title,
    summaryTitle:
      /\{models?\}/.test(template) && names.some((id) => !label(id))
        ? words.general
        : title,
    say,
    clock,
    since,
    meanwhile,
    checked,
    restored:
      company && name && kind !== "model_gone"
        ? say(words.works)
        : kind === "model_gone" || kind === "default_unanswered"
          ? say(words.answered)
          : words.resolved,
  };
}
