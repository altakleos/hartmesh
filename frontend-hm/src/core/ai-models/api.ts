import type { z } from "zod";

import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import {
  aiModelsSchema,
  checkSchema,
  companyKeysSchema,
  searchKeysSchema,
  summarySchema,
} from "./types";

/** A route answered with a refusal; `code` is the server's, `""` when none. */
export class AIModelsRefusal extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(code || `HTTP ${status}`);
    this.name = "AIModelsRefusal";
  }
}

async function codeOf(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: { code?: unknown } };
    return typeof body.detail?.code === "string" ? body.detail.code : "";
  } catch {
    return "";
  }
}

export async function request(path: string, init: RequestInit = {}) {
  const res = await fetch(getBackendBaseURL() + path, init);
  if (!res.ok) throw new AIModelsRefusal(await codeOf(res), res.status);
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

export const loadSearchKeys = (signal?: AbortSignal) =>
  call("/api/provider-keys", searchKeysSchema, { signal });

async function put(path: string, body: Record<string, unknown>) {
  await request(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function switchModel(name: string, on: boolean) {
  return put("/api/ai-models/switch", { name, on });
}

/**
 * Supply the previous selection so the Gateway can reject stale changes.
 * The cost confirmation is optional and omitted until granted.
 */
export function chooseDefault(
  name: string,
  from: string | null,
  companyPays: boolean,
) {
  return put("/api/ai-models/default", {
    name,
    ...(from !== null ? { from } : {}),
    ...(companyPays ? { company_pays: true } : {}),
  });
}
