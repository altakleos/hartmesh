import { z } from "zod";

import { AIModelsRefusal, call, request } from "./api";
import { readLines } from "./ndjson";
import { modelProviderSchema } from "./types";

const entry = modelProviderSchema.extend({
  id: z.string(),
  untested: z.boolean(),
  passes_on: z.boolean(),
  key: z.object({
    starts_with: z.array(z.string()),
    page: z.string().startsWith("https://").nullable(),
    found: z.object({ en: z.string(), zh: z.string() }).nullable(),
  }),
});
export type Entry = z.infer<typeof entry>;

export function loadKeyProviders(signal?: AbortSignal) {
  return call(
    "/api/provider-keys/catalog",
    z.object({ providers: z.array(entry) }),
    { signal },
  );
}

export function hint(value: string, chosen: Entry | null, providers: Entry[]) {
  const matches = (e: Entry) =>
    e.key.starts_with.some((prefix) => value.trim().startsWith(prefix));
  return chosen && !matches(chosen) ? providers.find(matches) : undefined;
}

const listing = z.object({
  first: z.boolean(),
  models: z.array(
    z.object({
      id: z.string(),
      name: z.string().nullable(),
      off: z.boolean(),
      offered: z.boolean(),
      logo: modelProviderSchema.omit({ name: true }),
    }),
  ),
});
export type Listing = z.infer<typeof listing>;
export type Choice = Listing["models"][number];

const result = z.discriminatedUnion("ok", [
  z.object({ id: z.string(), ok: z.literal(true) }),
  z.object({
    id: z.string(),
    ok: z.literal(false),
    code: z.enum([
      "address",
      "refused",
      "limit",
      "model",
      "not_now",
      "no_answer",
      "timeout",
    ]),
  }),
]);
const summary = z.object({
  id: z.string().nullable(),
  results: z.array(result),
  code: z.string().optional(),
});
export type Result = z.infer<typeof result>;

const path = "/api/company-model-keys";
export type Draft = { entry: Entry | null; address: string; key: string };
function post(
  { entry, address, key }: Draft,
  signal: AbortSignal,
  models?: string[],
) {
  return {
    signal,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...(entry ? { provider: entry.id } : { address: address.trim() }),
      key: key.trim(),
      models,
    }),
  };
}
export function checkKey(draft: Draft, signal: AbortSignal) {
  return call(path + "/check", listing, post(draft, signal));
}

export async function addKey(
  draft: Draft,
  models: string[],
  signal: AbortSignal,
  report: (item: Result) => void,
) {
  const response = await request(path, post(draft, signal, models));
  const waiting = new Set(models);
  for await (const line of readLines(response)) {
    signal.throwIfAborted();
    const item = result.safeParse(line);
    if (item.success && waiting.delete(item.data.id)) {
      report(item.data);
      continue;
    }
    const end = summary.parse(line);
    if (end.code) throw new AIModelsRefusal(end.code, response.status);
    if (
      waiting.size ||
      end.results.length !== models.length ||
      end.results.some((r, i) => r.id !== models[i]) ||
      Boolean(end.id) !== end.results.some((r) => r.ok)
    )
      break;
    return end;
  }
  throw new Error("Missing final result");
}
