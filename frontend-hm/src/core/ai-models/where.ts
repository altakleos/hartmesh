import { z } from "zod";

import { AIModelsRefusal, call } from "./api";
import { type Company, companySchema } from "./types";

/**
 * Where each model's text goes, as an administrator reads it.
 * Fields: `backend/docs/WHERE_TEXT_GOES.md`.
 */

const costSchema = z.union([
  z.object({ billed_by: z.string() }),
  z.object({
    step: z.enum(["much_less", "quarter", "half", "same", "times"]),
    /** How many times what the default costs, as the server says it: "2" or "2.5". */
    times: z.string().regex(/^\d+(\.\d)?$/),
    /** As the default, such a model asks first. */
    costly: z.boolean(),
    prices_of: z.string().nullable(),
  }),
]);

const whereSchema = z.object({
  handling: z.object({ state: z.string().nullable() }),
  companies: z.array(companySchema.extend({ ref: z.string() })),
  models: z.array(
    z.object({
      name: z.string(),
      ways: z.array(
        z.object({
          first: z.string(),
          runs: z.array(z.string()),
          passes_on: z.boolean(),
        }),
      ),
      adds: z.array(z.string()),
      drops: z.array(z.string()),
      /** Who built it, where that company gets the text. */
      maker: z.string().nullable(),
      maker_left_out: z.boolean(),
      cost: costSchema.nullable(),
    }),
  ),
  model_providers: z.record(
    z.string(),
    companySchema.extend({ passes_on: z.boolean() }),
  ),
  included: z.string().nullable(),
  /** What a model costs comes out of a budget the provider set aside. */
  budget: z.boolean(),
});

type Answer = z.infer<typeof whereSchema>;
export type Cost = z.infer<typeof costSchema>;
/** One way a model can be asked: who gets the text, and who gets it from there. */
export interface Way {
  first: Company;
  /** More than one: it is one of them. */
  onward: Company[];
  passesOn: boolean;
}
export interface ModelWhere {
  ways: Way[];
  adds: Company[];
  drops: Company[];
  maker: Company | null;
  makerLeftOut: boolean;
  cost: Cost | null;
}
export interface Where {
  /** All recipients have complete lists of countries. */
  everyCountryKnown: boolean;
  models: Map<string, ModelWhere>;
  modelProviders: Answer["model_providers"];
  included: string | null;
  budget: boolean;
  /** The oldest day of the prices shown; null where one of them has no day. */
  pricesOf: string | null;
}

export function read(answer: Answer): Where {
  const companies = new Map(answer.companies.map((one) => [one.ref, one]));
  const named = (ref: string) => {
    const company = companies.get(ref);
    if (!company) throw new Error("A company without its facts");
    return company;
  };
  const days = answer.models.flatMap(({ cost }) =>
    cost && "step" in cost ? [cost.prices_of] : [],
  );
  return {
    everyCountryKnown:
      answer.handling.state === "countries" || answer.handling.state === null,
    models: new Map(
      answer.models.map((model) => [
        model.name,
        {
          ways: model.ways.map((way) => {
            const first = named(way.first);
            return {
              first,
              onward: way.runs.map(named).filter(({ id }) => id !== first.id),
              passesOn: way.passes_on,
            };
          }),
          adds: model.adds.map(named),
          drops: model.drops.map(named),
          maker: model.maker === null ? null : named(model.maker),
          makerLeftOut: model.maker_left_out,
          cost: model.cost,
        },
      ]),
    ),
    modelProviders: answer.model_providers,
    included: answer.included,
    budget: answer.budget,
    pricesOf: days.includes(null)
      ? null
      : ((days as string[]).sort()[0] ?? null),
  };
}

/** The server has no such route: it doesn't tell where the text goes. */
export const isAbsent = (reason: unknown) =>
  reason instanceof AIModelsRefusal && reason.status === 404;

/** The page isn't kept from anybody for longer than this by an answer that doesn't come. */
const AT_MOST_MS = 8_000;

export async function loadWhere(
  locale: string,
  signal: AbortSignal,
): Promise<Where> {
  return read(
    await call(
      `/api/ai-models/where-text-goes?language=${encodeURIComponent(locale)}`,
      whereSchema,
      { signal: AbortSignal.any([signal, AbortSignal.timeout(AT_MOST_MS)]) },
    ),
  );
}
