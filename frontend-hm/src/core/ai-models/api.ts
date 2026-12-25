import { z } from "zod";

import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import {
  type Company,
  aiModelsSchema,
  checkSchema,
  companyKeysSchema,
  companySchema,
  summarySchema,
} from "./types";

/** A route answered with a refusal; `code` is the server's, `""` when none. */
export class AIModelsRefusal extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
    /** Those a refused act would have brought, which nobody was shown. */
    readonly companies: Company[] = [],
  ) {
    super(code || `HTTP ${status}`);
    this.name = "AIModelsRefusal";
  }
}

const refusalSchema = z.object({
  detail: z.object({
    code: z.string(),
    companies: z.array(companySchema).optional(),
  }),
});

async function refusalOf(res: Response): Promise<AIModelsRefusal> {
  const body = refusalSchema.safeParse(await res.json().catch(() => null));
  const { code = "", companies } = body.data?.detail ?? {};
  return new AIModelsRefusal(code, res.status, companies);
}

export async function request(path: string, init: RequestInit = {}) {
  const res = await fetch(getBackendBaseURL() + path, init);
  if (!res.ok) throw await refusalOf(res);
  return res;
}

export async function call<T>(
  path: string,
  schema: z.ZodType<T>,
  init: RequestInit = {},
): Promise<T> {
  const res = await request(path, init);
  return schema.parse(await res.json());
}

export const loadAIModels = (signal?: AbortSignal) =>
  call("/api/ai-models", aiModelsSchema, { signal });

export const loadSummary = (signal?: AbortSignal) =>
  call("/api/ai-models/summary", summarySchema, { signal });

export function checkNotice(notice: string, signal: AbortSignal) {
  return call("/api/ai-models/notices/check", checkSchema, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ notice }),
    signal,
  });
}

export const loadCompanyKeys = (signal?: AbortSignal) =>
  call("/api/company-model-keys", companyKeysSchema, { signal });

async function put(path: string, body: Record<string, unknown>) {
  return request(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

const switchedSchema = z.object({
  /** Whom the act brought, and who no longer gets anybody's chats. */
  added: z.array(companySchema),
  gone: z.array(companySchema),
});

/**
 * *shown* are the companies the question named: the server refuses a switch
 * that would bring another one. Without it the server isn't told of any, and
 * doesn't tell which no longer get text.
 */
export async function switchModel(
  name: string,
  on: boolean,
  locale: string,
  shown: Company[] | null,
): Promise<z.infer<typeof switchedSchema>> {
  if (!shown) {
    await put("/api/ai-models/switch", { name, on });
    return { added: [], gone: [] };
  }
  const response = await put(
    `/api/ai-models/switch?language=${encodeURIComponent(locale)}`,
    { name, on, companies: shown.map(({ id }) => id) },
  );
  return switchedSchema.parse(await response.json());
}

/**
 * Supply the previous selection so the Gateway can reject stale changes.
 * The cost confirmation is optional and omitted until granted.
 */
export async function chooseDefault(
  name: string,
  from: string | null,
  companyPays: boolean,
) {
  await put("/api/ai-models/default", {
    name,
    ...(from !== null ? { from } : {}),
    ...(companyPays ? { company_pays: true } : {}),
  });
}
