import { z } from "zod";

/** Validate the entire model list before rendering any controls. */

const id = z.union([z.string(), z.number()]).transform(String);

export const askedSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("provider") }),
  z.object({
    kind: z.literal("company"),
    key: id,
    model_id: z.string().nullish(),
    model_provider: z.string().nullable(),
  }),
]);

export const modelRowSchema = z.object({
  name: z.string(),
  display_name: z.string().nullable(),
  model_provider: z.string().nullable(),
  logo: z.object({ picture: z.string().nullable(), letter: z.string() }),
  asked: z.array(askedSchema),
  on: z.boolean(),
  switched_off: z
    .object({ by: z.string().nullable(), at: z.string().nullable() })
    .nullable(),
  default: z.boolean(),
  answering: z.boolean(),
  people_last_30_days: z.number().int().nonnegative(),
  custom_agents: z.number().int().nonnegative(),
  subagents: z.number().int().nonnegative(),
  /** The heading a model stands under, where the server has one. */
  good_for: z.enum(["most_work", "harder_work"]).optional().catch(undefined),
});

const placeSchema = z.object({
  code: z.string(),
  name: z.string(),
  /** The name inside a sentence. */
  in_text: z.string(),
});

/** A company that gets text. What is null or empty is not known. */
export const companySchema = z.object({
  id: z.string(),
  /** A kind this page doesn't know counts by its name alone. */
  kind: z.string(),
  name: z.string().nullable(),
  based_in: placeSchema.nullable(),
  owner_in: placeSchema.nullable(),
  handles_in: z
    .object({
      places: z.array(placeSchema),
      mostly: z.boolean(),
      note: z.string().nullable(),
    })
    .nullable(),
  trains: z.string().nullable(),
  trains_note: z.string().nullable(),
  read: z.string().nullable(),
});

export const keyStateSchema = z.enum([
  "needs_replacing",
  "refused",
  "at_limit",
  "turns_away",
  "unused",
  "not_answering",
  "working",
]);

const noticeSchema = z.object({
  id: z.string(),
  kind: z.string(),
  asks: z.boolean(),
  since: z.string().nullish(),
  nobody_can_reply: z.boolean().optional(),
  provider_keeps_keys: z.boolean().optional(),
  key: z
    .object({
      kind: z.string(),
      id: id.optional(),
      model_provider: z.string().nullish(),
    })
    .nullish(),
  models: z.array(z.string()).optional(),
  meanwhile: z
    .array(
      z.object({
        model: z.string(),
        answered_by: z.string().nullish(),
        through: z
          .object({
            kind: z.string(),
            key: id.optional(),
            model_provider: z.string().nullish(),
          })
          .nullable(),
      }),
    )
    .optional(),
});

export const modelProviderSchema = z.object({
  name: z.string(),
  picture: z.string().nullable(),
  letter: z.string(),
});

export const aiModelsSchema = z.object({
  rows: z.array(modelRowSchema),
  default: z
    .object({
      name: z.string().nullable(),
      source: z.string().nullable(),
      by: z.string().nullable(),
      at: z.string().nullable(),
      answering: z.boolean(),
      answered_by: z.string().nullable(),
    })
    .nullable(),
  switched_on: z.number().int().nonnegative(),
  asks_for_administrator: z.boolean(),
  keys: z.array(
    z.object({
      id,
      state: keyStateSchema,
      people_last_30_days: z.number().int().nonnegative(),
      custom_agents: z.number().int().nonnegative(),
      subagents: z.number().int().nonnegative(),
    }),
  ),
  provider_keeps_keys: z.boolean(),
  problem: z.string().nullable(),
  notices: z.array(noticeSchema),
  model_providers: z.record(z.string(), modelProviderSchema),
});

export const summarySchema = z.object({
  switched_on: z.number().int().nonnegative(),
  asks_for_administrator: z.boolean(),
  notices: z.array(noticeSchema),
});

export const checkSchema = summarySchema.extend({
  checks: z.array(z.object({ at: z.string(), works: z.boolean() })),
});

export type ModelNotice = z.infer<typeof noticeSchema>;

/** `GET /api/company-model-keys`: only what the page reads from it. */
export const companyKeysSchema = z.object({
  keys: z.array(
    z.object({
      id,
      provider: z.string().nullable(),
      address: z.string().nullable(),
      last_four: z.string().nullable(),
      models: z.array(z.string()).optional(),
      added_at: z.string().nullable().optional(),
      added_by_id: z.string().nullish(),
      version: z.number().int().nonnegative().optional(),
      readable: z.boolean().optional(),
      address_changed: z.boolean().optional(),
      first: z.boolean().optional(),
    }),
  ),
  provider_managed: z.boolean(),
  problem: z.string().nullable(),
});

export type Company = z.infer<typeof companySchema>;
export type Asked = z.infer<typeof askedSchema>;
export type ModelRow = z.infer<typeof modelRowSchema>;
export type AIModels = z.infer<typeof aiModelsSchema>;
export type ModelProvider = z.infer<typeof modelProviderSchema>;
export type Summary = z.infer<typeof summarySchema>;
export type CompanyKeys = z.infer<typeof companyKeysSchema>;
export type CompanyKey = CompanyKeys["keys"][number];
export type KeyState = z.infer<typeof keyStateSchema>;
