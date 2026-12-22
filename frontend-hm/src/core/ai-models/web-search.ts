import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { useAuth } from "@/core/auth/AuthProvider";

import { call } from "./api";

const entry = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  picture: z
    .string()
    .regex(/^\/api\/[^\\\s]+$/)
    .nullable(),
});
const found = z.object({ en: z.string(), zh: z.string() });
const page = z
  .string()
  .url()
  .startsWith("https://")
  .refine((value) => {
    if (!URL.canParse(value)) return false;
    const url = new URL(value);
    return !url.username && !url.password && !/[\\\s]/.test(value);
  });
const offer = entry.extend({
  verified: z.string().nullable(),
  found: found.nullish(),
  page: page.nullish(),
  web_fetch: z.boolean(),
});
const row = entry.extend({
  source: z.enum(["builtin", "provider", "company"]),
  state: z.enum([
    "working",
    "refused",
    "at_limit",
    "not_answering",
    "needs_replacing",
  ]),
  since: z.string().nullable(),
  last_four: z.string().length(4).nullish(),
  added_by: z.string().nullish(),
  added_at: z.string().nullish(),
  found: found.nullish(),
  page: page.nullish(),
  web_fetch: z.boolean().optional(),
});
const snapshot = z
  .object({
    version: z.number().int().nonnegative(),
    chosen: z.string(),
    provider_keeps_keys: z.boolean(),
    problem: z.string().nullable(),
    by: z.string().nullable(),
    at: z.string().nullable(),
    after_removal: z.string(),
    rows: z.array(row),
    offers: z.array(offer),
  })
  .refine(
    ({ rows, chosen }) =>
      rows.some((r) => r.id === chosen) &&
      rows.some((r) => r.source === "builtin") &&
      new Set(rows.map((r) => r.id)).size === rows.length,
  );
/** The installation's configuration sets the search; nothing to choose here. */
const configured = z.object({ source: z.literal("configuration") });
const reading = z.union([configured, snapshot]);
type Reading = z.infer<typeof reading>;

export type SearchRow = z.infer<typeof row>;
export type SearchOffer = z.infer<typeof offer>;
export type Searches = z.infer<typeof snapshot>;
export type SearchChange = { id: string } & (
  | { action: "check" }
  | { action: "choose" | "remove" }
  | { action: "replace" | "add"; key: string }
);

const path = "/api/ai-models/web-search";
export const searchCache = (account: string) => ["web-search", account];
/** The searches to choose from, if this reading has any. */
export const searchesIn = (read?: Reading): Searches | undefined =>
  read && "rows" in read ? read : undefined;

/** Read, and end in time even when a stalled reply ignores being aborted. */
async function readSearches(signal: AbortSignal) {
  const limit = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      limit.abort();
      reject(new DOMException("Expired", "TimeoutError"));
    }, 10_000);
  });
  try {
    return await Promise.race([
      call(path, reading, { signal: AbortSignal.any([signal, limit.signal]) }),
      late,
    ]);
  } finally {
    clearTimeout(timer);
  }
}

export function useWebSearch() {
  const { user } = useAuth();
  return useQuery({
    queryKey: searchCache(user?.id ?? ""),
    queryFn: ({ signal }) => readSearches(signal),
    enabled: user?.system_role === "admin",
    networkMode: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
    gcTime: 0,
  });
}

// The input is kept out of mutation caches and query keys.
export function changeSearch(
  change: SearchChange,
  version: number,
  signal: AbortSignal,
) {
  return call(path, snapshot, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...change, version }),
    signal,
  });
}
