/**
 * Phrases recipients and relative prices for the "AI models" page. Pure functions
 * over the server's response; absent facts yield the wording for gaps.
 */
import { fillEntry as fill } from "@/core/connections/presentation";
import type { aiModelsEn } from "@/core/i18n/locales/ai-models-en";
import { nameList } from "@/core/i18n/name-list";

import type { Company } from "./types";
import type { Cost, ModelWhere, Way, Where } from "./where";

export type CompaniesCopy = (typeof aiModelsEn)["companies"];
export interface Words {
  copy: CompaniesCopy;
  locale: string;
}

const isOnward = ({ kind }: Company) => kind === "unknown_onward";

/** A day without an hour is the same day wherever it is read. */
export function dayText(day: string, locale: string): string {
  const date = new Date(day);
  return Number.isFinite(date.valueOf())
    ? new Intl.DateTimeFormat(locale, {
        dateStyle: "long",
        timeZone: "UTC",
      }).format(date)
    : day;
}

export function nameOf(company: Company, copy: CompaniesCopy): string {
  return (
    company.name ??
    (isOnward(company) ? copy.unknownCompanies : copy.unknownCompany)
  );
}

function names(
  companies: Company[],
  { copy, locale }: Words,
  type: "conjunction" | "disjunction" = "conjunction",
): string {
  // One company can stand there twice, with the facts of two ways.
  const each = [...new Set(companies.map((one) => nameOf(one, copy)))];
  return nameList(each, locale, type);
}

type Seat = "plain" | "based" | "owned" | "both";
/** An owner in another country is never left out. */
function seated(
  entries: Record<Seat, string>,
  company: Company,
  copy: CompaniesCopy,
): string {
  const { based_in: based, owner_in: owner } = company;
  return fill(
    entries[based ? (owner ? "both" : "based") : owner ? "owned" : "plain"],
    {
      company: nameOf(company, copy),
      country: based?.in_text ?? "",
      owner: owner?.in_text ?? "",
    },
  );
}

/** Subtitle of a row naming the recipients after the first; null without any. */
function onwardLine({ first, onward }: Way, { copy }: Words): string | null {
  if (first.kind === "unknown") return copy.nobodyKnows;
  if (!onward.length) return null;
  if (onward.some(isOnward)) return copy.onward;
  if (onward.length === 1) return seated(copy.at, onward[0]!, copy);
  const [one] = onward;
  const together =
    one!.based_in &&
    onward.every(
      ({ based_in, owner_in }) =>
        based_in?.code === one!.based_in!.code && !owner_in,
    );
  return fill(together ? copy.oneOf.based : copy.oneOf.plain, {
    n: onward.length,
    country: one!.based_in?.in_text ?? "",
  });
}

export function rowLine(
  model: Pick<ModelWhere, "ways">,
  words: Words,
): string | null {
  const lines = model.ways.flatMap((way) => onwardLine(way, words) ?? []);
  return lines.length ? [...new Set(lines)].join(" · ") : null;
}

/** Above the list, so that a row without a second company doesn't look like a safe one. */
export function throughLine(where: Where, { copy }: Words): string | null {
  const ways = [...where.models.values()].flatMap((model) => model.ways);
  const first = ways[0]?.first;
  return first &&
    first.kind !== "unknown" &&
    ways.every((way) => way.first.id === first.id) &&
    ways.some((way) => way.onward.length > 0)
    ? seated(copy.through, first, copy)
    : null;
}

/** The first sentence of a model's details. */
export function goesSentence(model: ModelWhere, words: Words): string {
  const { copy, locale } = words;
  const plain: Company[] = [];
  const others = new Set<string>();
  for (const { first, onward } of model.ways) {
    const company = nameOf(first, copy);
    if (first.kind === "unknown") others.add(copy.goes.unknown);
    else if (onward.some(isOnward))
      others.add(fill(copy.goes.onward, { company }));
    else if (onward.length > 1)
      others.add(
        fill(copy.goes.oneOf, {
          company,
          companies: names(onward, words, "disjunction"),
        }),
      );
    else plain.push(first, ...onward);
  }
  return [
    ...(plain.length
      ? [fill(copy.goes.to, { companies: names(plain, words) })]
      : []),
    ...others,
  ].join(locale === "zh-CN" ? "" : " ");
}

export interface Known {
  company: Company;
  /** From whom it gets the text, where people's text doesn't go to it first. */
  from: string | null;
  passesOn: boolean;
}

/** A model's companies with their facts. Whom nobody can name has none: the sentence says so. */
export function known(
  ways: Way[],
  copy: CompaniesCopy,
  only?: Company[],
): Known[] {
  const found: Known[] = [];
  const add = (one: Known) => {
    if (one.company.name === null) return;
    if (only && !only.some(({ id }) => id === one.company.id)) return;
    const same = found.find(({ company }) => company === one.company);
    if (!same) found.push(one);
    else if (one.from === null) Object.assign(same, one);
  };
  for (const { first, onward, passesOn } of ways) {
    add({ company: first, from: null, passesOn });
    for (const company of onward)
      add({ company, from: nameOf(first, copy), passesOn: false });
  }
  // What the server told since: a company the page didn't know of yet.
  for (const company of only ?? [])
    if (!found.some((one) => one.company.id === company.id))
      add({ company, from: null, passesOn: false });
  return found;
}

/** The facts of one company, as label and text. */
export function factsOf(
  { company, passesOn }: Omit<Known, "from">,
  { copy, locale }: Words,
): [string, string][] {
  const { facts } = copy;
  const { based_in: based, owner_in: owner, handles_in: handles } = company;
  const seat = fill(
    based
      ? owner
        ? facts.seatOwner
        : facts.seat
      : owner
        ? facts.ownerOnly
        : facts.unknown,
    { country: based?.name ?? "", owner: owner?.in_text ?? "" },
  );
  const places = handles?.places ?? [];
  const mostly = places.length > 0 && handles?.mostly;
  const kind = !places.length ? "anywhere" : mostly ? "mostly" : "places";
  const handled = fill(facts[handles?.note ? (`${kind}Note` as const) : kind], {
    places: new Intl.ListFormat(locale).format(
      places.map((place, n) => (n || mostly ? place.in_text : place.name)),
    ),
    note: handles?.note ?? "",
  });
  const trains =
    company.trains_note ??
    (company.trains === "no"
      ? fill(facts.trainsNo, { company: nameOf(company, copy) })
      : company.trains === "may"
        ? facts.trainsMay
        : facts.unknown);
  return [
    [facts.based, seat],
    [facts.handles, handled],
    ...(passesOn ? [[facts.passes, facts.onward] as [string, string]] : []),
    [facts.trains, trains],
  ];
}

/** The oldest day any of these facts was read; null where nothing was. */
export function readLine(
  companies: Company[],
  { copy, locale }: Words,
): string | null {
  const [oldest] = companies.flatMap(({ read }) => read ?? []).sort();
  return oldest
    ? fill(copy.facts.read, { date: dayText(oldest, locale) })
    : null;
}

/** Beside the default, or who bills; null where nothing can be said. */
export function costText(
  cost: Cost | null,
  defaultName: string,
  { copy, locale }: Words,
): { text: string; prices: string | null } | null {
  if (!cost) return null;
  if ("billed_by" in cost)
    return {
      text: fill(copy.cost.billed, { modelProvider: cost.billed_by }),
      prices: null,
    };
  const text = fill(copy.cost[cost.step], {
    default: defaultName,
    n: new Intl.NumberFormat(locale).format(Number(cost.times)),
  });
  const between = locale === "zh-CN" ? "" : " ";
  return {
    text: cost.included_runs_out_sooner
      ? text + between + copy.cost.sooner
      : text,
    prices:
      cost.prices_of &&
      fill(copy.cost.prices, { date: dayText(cost.prices_of, locale) }),
  };
}

export const isCostly = (cost: Cost | null) =>
  cost !== null && "step" in cost && cost.step === "times";

/** The first words of the question at a switch: who gets everybody's chats from then on. */
export function bringsText(ways: Way[], added: Company[], words: Words) {
  const { on } = words.copy;
  const ids = new Set(added.map(({ id }) => id));
  if (ids.size === 1) {
    const [one] = added;
    return isOnward(one!) ? on.onward : seated(on, one!, words.copy);
  }
  const alternatives = ways.some(
    ({ onward }) =>
      onward.length > 1 &&
      added.every(({ id }) => onward.some((one) => one.id === id)),
  );
  return alternatives
    ? fill(on.oneOf, { companies: names(added, words, "disjunction") })
    : fill(on.several, { companies: names(added, words) });
}

export function dropsText(gone: Company[], words: Words): string | null {
  if (!gone.length) return null;
  const { off } = words.copy;
  const many =
    gone.some(isOnward) || new Set(gone.map(({ id }) => id)).size > 1;
  return fill(many ? off.many : off.one, { companies: names(gone, words) });
}

/** Names to announce after a change. Nameless recipients are omitted. */
const namedNow = (added: Company[]) =>
  added.filter(({ name }) => name !== null);

export function doneText(
  model: string,
  on: boolean,
  { added, gone }: { added: Company[]; gone: Company[] },
  words: Words,
): string {
  const { done } = words.copy;
  const now = namedNow(added);
  if (on)
    return now.length
      ? fill(done.named, { model, companies: names(now, words) })
      : fill(done.on, { model });
  return gone.length
    ? fill(done.gone, { model, companies: names(gone, words) })
    : fill(done.off, { model });
}

/** Behind what is said of a key that was saved; null where it brought nobody. */
export function keyNamedText(
  added: Company[] | undefined,
  words: Words,
): string | null {
  const now = namedNow(added ?? []);
  return now.length
    ? fill(words.copy.keyNamed, { companies: names(now, words) })
    : null;
}

export function keyAddsText(added: Company[], words: Words): string | null {
  return added.length
    ? fill(words.copy.keyAdds, { companies: names(added, words) })
    : null;
}
