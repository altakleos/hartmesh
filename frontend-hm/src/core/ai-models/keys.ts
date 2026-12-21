import { z } from "zod";

import { AIModelsRefusal, call, request } from "./api";
import { readLines } from "./ndjson";
import { modelProviderSchema, type CompanyKey } from "./types";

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

export type SavedKey = CompanyKey & { version: number; models: string[] };
const route = (item: CompanyKey) => path + "/" + encodeURIComponent(item.id);
const inventory = listing.omit({ first: true });

export function loadChoices(item: CompanyKey, signal: AbortSignal) {
  return call(route(item) + "/choices", inventory, { signal });
}

export function discover(item: CompanyKey, signal: AbortSignal) {
  return call(
    route(item) + "/discover",
    inventory.extend({
      new: z.array(z.string()),
      since: z.string().nullable(),
      reached: z.number().int().nonnegative(),
    }),
    { method: "POST", signal },
  );
}

function update(item: SavedKey, body: object, signal: AbortSignal) {
  return {
    method: "PUT",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, version: item.version }),
  };
}

export function prioritize(item: SavedKey, signal: AbortSignal) {
  return call(
    route(item) + "/first",
    z.object({ id: z.literal(item.id), first: z.literal(!item.first) }),
    update(item, { first: !item.first }, signal),
  );
}

export function removeKey(item: SavedKey, last: boolean, signal: AbortSignal) {
  const query = new URLSearchParams({ version: String(item.version) });
  if (last) query.set("last_model", "1");
  return call(
    route(item) + "?" + query.toString(),
    z.object({ id: z.literal(item.id) }),
    { method: "DELETE", signal },
  );
}

const outcome = summary.extend({
  replaced: z.boolean().optional(),
  lost: z.array(z.string()).optional(),
  reason: z.enum(["default", "none"]).optional(),
});

export async function editKey(
  item: SavedKey,
  change:
    | { key: string; models?: string[] }
    | { models: string[]; last_model?: boolean },
  signal: AbortSignal,
  report: (test: Result) => void,
) {
  const replacing = "key" in change;
  const expected = replacing
    ? item.models.filter((id) => !change.models || change.models.includes(id))
    : change.models.filter((id) => !item.models.includes(id));
  const response = await request(
    route(item) + (replacing ? "" : "/models"),
    update(item, change, signal),
  );
  const waiting = [...expected];
  for await (const line of readLines(response)) {
    signal.throwIfAborted();
    const test = result.safeParse(line);
    if (test.success) {
      const i = waiting.indexOf(test.data.id);
      if (i < 0) break;
      waiting.splice(i, 1);
      report(test.data);
      continue;
    }
    const end = outcome.parse(line);
    if (end.code) throw new AIModelsRefusal(end.code, response.status);
    if (
      end.id !== item.id ||
      waiting.length ||
      end.results.length !== expected.length ||
      end.results.some((r, i) => r.id !== expected[i]) ||
      (replacing && end.replaced === undefined)
    )
      break;
    return end;
  }
  throw new Error("Incomplete key update");
}
