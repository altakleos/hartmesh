import { fillEntry } from "@/core/connections/presentation";
import type { aiModelsEn } from "@/core/i18n/locales/ai-models-en";

import type {
  AIModels,
  Asked,
  CompanyKey,
  KeyState,
  ModelProvider,
  ModelRow,
} from "./types";

type Copy = typeof aiModelsEn;
type Sources = Copy["source"];

export interface SourceContext {
  copy: Copy;
  /** The provider's name, or null where none is set. */
  provider: string | null;
  /** Key metadata for distinguishing duplicate providers. */
  keys: CompanyKey[];
  /** Provider display data from the Gateway. */
  providers: Record<string, ModelProvider>;
}

interface Form {
  entry: { [F in keyof Sources]: [F, keyof Sources[F]] }[keyof Sources];
  args: Record<string, string>;
}

export function hostOf(address: string | null): string | null {
  try {
    return address ? new URL(address).host : null;
  } catch {
    return null;
  }
}

type Lookup = Pick<SourceContext, "keys" | "providers">;
export function keyFacts(asked: Asked & { kind: "company" }, context: Lookup) {
  const held = context.keys.find((item) => item.id === asked.key);
  const id = asked.model_provider ?? held?.provider ?? null;
  const name =
    (id && context.providers[id]?.name) ??
    hostOf(held?.address ?? null) ??
    id ??
    "";
  const twins =
    id !== null &&
    context.keys.filter((item) => item.provider === id).length > 1;
  return { name, four: twins ? (held?.last_four ?? null) : null };
}

export function firstKeyProvider(
  asked: Asked[],
  context: Lookup,
): string | null {
  const first = asked[0];
  return first?.kind === "company" ? keyFacts(first, context).name : null;
}

function formOf(asked: Asked[], context: SourceContext): Form | null {
  const [first, second] = asked;
  if (!first) return null;
  const named = context.provider !== null;
  const provider = context.provider ?? "";
  if (first.kind === "provider") {
    if (second?.kind !== "company")
      return {
        entry: ["provider", named ? "named" : "unnamed"],
        args: { provider },
      };
    const { name, four } = keyFacts(second, context);
    const variant =
      `${named ? "named" : "unnamed"}${four ? "Four" : ""}` as const;
    return {
      entry: ["providerThenKey", variant],
      args: { provider, modelProvider: name, four: four ?? "" },
    };
  }
  const one = keyFacts(first, context);
  if (!second)
    return {
      entry: ["key", one.four ? "four" : "plain"],
      args: { modelProvider: one.name, four: one.four ?? "" },
    };
  if (second.kind === "provider") {
    const variant =
      `${named ? "named" : "unnamed"}${one.four ? "Four" : ""}` as const;
    return {
      entry: ["keyThenProvider", variant],
      args: { provider, modelProvider: one.name, four: one.four ?? "" },
    };
  }
  const two = keyFacts(second, context);
  const variant =
    one.four && two.four
      ? "bothFour"
      : one.four
        ? "firstFour"
        : two.four
          ? "secondFour"
          : "plain";
  return {
    entry: ["twoKeys", variant],
    args: {
      modelProvider: one.name,
      four: one.four ?? "",
      other: two.name,
      otherFour: two.four ?? "",
    },
  };
}

function render(form: Form, table: Sources): string {
  const [sentence, variant] = form.entry;
  const group = table[sentence] as Record<string, string>;
  return fillEntry(group[variant as string]!, form.args);
}

export function sourceLine(
  asked: Asked[],
  context: SourceContext,
): string | null {
  const form = formOf(asked, context);
  return form && render(form, context.copy.source);
}

/**
 * Collapse repeated labels of available models. Map insertion order
 * makes the earliest label win when the counts are equal.
 */
export function saidOnce(rows: ModelRow[], context: SourceContext) {
  const counts = new Map<string, { names: string[]; form: Form }>();
  if (context.keys.length) {
    for (const row of rows) {
      if (!row.on || !row.answering) continue;
      const form = formOf(row.asked, context);
      if (!form) continue;
      const line = render(form, context.copy.source);
      const entry = counts.get(line) ?? { names: [], form };
      entry.names.push(row.name);
      counts.set(line, entry);
    }
  }
  let best: { names: string[]; form: Form } | null = null;
  for (const entry of counts.values()) {
    if (
      entry.names.length >= 3 &&
      entry.names.length > (best?.names.length ?? 0)
    )
      best = entry;
  }
  return {
    above: best && render(best.form, context.copy.above),
    quiet: new Set(best?.names ?? []),
  };
}

/** Suppress the all-clear message if any item needs attention. */
export function topSentence(
  facts: {
    hasKey: boolean;
    provider: string | null;
    notices: number;
    silent: boolean;
    noneOn: boolean;
    searchSays: boolean;
  },
  copy: Copy,
): string {
  if (facts.hasKey) return copy.top.general;
  const quiet =
    !facts.notices && !facts.silent && !facts.noneOn && !facts.searchSays;
  const named = facts.provider !== null;
  const entry = quiet
    ? named
      ? copy.top.named
      : copy.top.unnamed
    : named
      ? copy.top.namedShort
      : copy.top.unnamedShort;
  return fillEntry(entry, { provider: facts.provider ?? "" });
}

/** Managed subagents follow the parent conversation and have no separate choice. */
export function switchQuestion(
  row: ModelRow,
  defaultName: string,
  copy: Copy,
): string | null {
  const n = row.people_last_30_days;
  const m = row.custom_agents;
  const off = copy.off;
  const entry =
    n && m
      ? n === 1
        ? m === 1
          ? off.bothOneEach
          : off.bothOnePerson
        : m === 1
          ? off.bothOneAgent
          : off.both
      : n
        ? n === 1
          ? off.onePerson
          : off.people
        : m
          ? m === 1
            ? off.oneAgent
            : off.agents
          : null;
  return entry && fillEntry(entry, { n, m, default: defaultName });
}

const KEY_STATES: Partial<Record<KeyState, keyof Copy["lead"]>> = {
  needs_replacing: "keyReplace",
  refused: "keyRefused",
  turns_away: "keyRefused",
  at_limit: "keyLimit",
  not_answering: "keySilent",
};

/** The state line of "Your company's own keys": the first key in trouble. */
export function keysLine(models: AIModels, context: SourceContext): string {
  const lead = context.copy.lead;
  const provider = context.provider;
  if (models.provider_keeps_keys)
    return provider
      ? fillEntry(lead.keysKept, { provider })
      : lead.keysKeptUnnamed;
  if (!models.keys.length) return lead.noKeys;
  for (const key of models.keys) {
    const entry = KEY_STATES[key.state];
    if (!entry) continue;
    const held = context.keys.find((item) => item.id === key.id);
    const facts = keyFacts(
      { kind: "company", key: key.id, model_provider: held?.provider ?? null },
      context,
    );
    return fillEntry(lead[entry], { modelProvider: facts.name });
  }
  return models.keys.length === 1
    ? lead.keysOne
    : fillEntry(lead.keysMany, { n: models.keys.length });
}

/** Search priority follows the Gateway's provider list. */
export function searchLine(
  providers: { provider: string; kind: string; source: string }[],
  name: (id: string) => string,
  copy: Copy,
): string {
  const set = providers.find(
    (item) => item.kind === "tools" && item.source !== "none",
  );
  return set ? name(set.provider) : copy.lead.builtIn;
}
