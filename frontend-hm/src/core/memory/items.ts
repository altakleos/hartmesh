import { fetch } from "../api/fetcher";
import { getBackendBaseURL } from "../config";

import type {
  MemoryFactInput,
  MemoryFactPatchInput,
  MemoryItem,
  MemoryItemAnswer,
  MemoryList,
  MemoryListQuery,
} from "./types";

export const MEMORY_PAGE_SIZE = 100;
const READ_LIMIT_MS = 20_000;

export class MemoryRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** `memory_full` when an item found no room. */
    readonly code?: string,
  ) {
    super(message);
  }
}

/** One id can be in two memories, so rows, focus and merging go by both. */
export function itemKey(item: Pick<MemoryItem, "id" | "agent_name">) {
  return `${item.agent_name ?? ""}\u0000${item.id}`;
}

export function listQuery({ search, before, limit }: MemoryListQuery) {
  const query = new URLSearchParams({
    limit: String(limit ?? MEMORY_PAGE_SIZE),
  });
  if (search) query.set("search", search);
  if (before) query.set("before", before);
  return query.toString();
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(
    `${getBackendBaseURL()}/api/memory${path}`,
    init,
  );
  if (!response.ok) {
    const body = (await response.json().catch(() => undefined)) as
      | { detail?: { code?: string } }
      | undefined;
    throw new MemoryRequestError(
      `Memory request failed (${response.status})`,
      response.status,
      body?.detail?.code,
    );
  }
  return (await response.json()) as T;
}

export function listMemoryItems(query: MemoryListQuery) {
  return call<MemoryList>(`/items?${listQuery(query)}`, {
    signal: AbortSignal.timeout(READ_LIMIT_MS),
  });
}

/** A custom agent's item is changed in that agent's memory. */
function factPath(item?: MemoryItem) {
  const query = new URLSearchParams({ answer: "item" });
  if (item?.agent_name) query.set("agent_name", item.agent_name);
  return `/facts${item ? `/${encodeURIComponent(item.id)}` : ""}?${query.toString()}`;
}

function send(method: string, path: string, body?: unknown) {
  return call<MemoryItemAnswer>(path, {
    method,
    ...(body !== undefined && {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
}

export function addMemoryItem(input: MemoryFactInput) {
  return send("POST", factPath(), input);
}

export function changeMemoryItem(
  item: MemoryItem,
  input: MemoryFactPatchInput,
) {
  return send("PATCH", factPath(item), input);
}

export function removeMemoryItem(item: MemoryItem) {
  return send("DELETE", factPath(item));
}
