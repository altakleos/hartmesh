import { fetch as fetchWithAuth } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import type { AgentThread, ThreadTokenUsageResponse } from "./types";

export type ThreadCompactResponse = {
  thread_id: string;
  compacted: boolean;
  reason?: string | null;
  removed_message_count: number;
  preserved_message_count: number;
  summary_updated: boolean;
  checkpoint_id?: string | null;
  total_tokens: number;
};

export type CompactThreadContextOptions = {
  signal?: AbortSignal;
  agentName?: string | null;
  modelName?: string | null;
};

export type ThreadBranchResponse = {
  thread_id: string;
  parent_thread_id: string;
  parent_checkpoint_id: string;
  branched_from_message_id: string;
  workspace_clone_mode: string;
};

export type BranchThreadFromTurnInput = {
  messageId: string;
  messageIds?: string[];
  title?: string;
};

export type ThreadMetadataPatch = Record<string, unknown>;

/**
 * The subset of thread fields the Gateway ``PATCH /api/threads/{id}`` handler
 * returns with meaningful values. The endpoint's ``ThreadResponse`` model also
 * serializes default ``values`` and ``interrupts``, but PATCH leaves those empty;
 * callers that need state should read it via a full thread fetch instead.
 */
export type ThreadMetadataPatchResponse = Pick<
  AgentThread,
  "thread_id" | "status" | "created_at" | "updated_at" | "metadata"
>;

async function readThreadAPIError(
  response: Response,
  fallback: string,
): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail) {
      return body.detail;
    }
  } catch {
    // Fall through to the caller-provided message.
  }
  return fallback;
}

export async function fetchThreadTokenUsage(
  threadId: string,
): Promise<ThreadTokenUsageResponse | null> {
  const response = await fetchWithAuth(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/token-usage`,
    {
      method: "GET",
    },
  );

  if (!response.ok) {
    if (response.status === 403 || response.status === 404) {
      return null;
    }
    throw new Error("Failed to load thread token usage.");
  }

  return (await response.json()) as ThreadTokenUsageResponse;
}

/** A refused branch, with the code that selects what the person reads. */
export class ThreadBranchError extends Error {
  constructor(
    /** The server's own sentence, or an empty one when it sent none. */
    public detail: string,
    public status: number,
    public reason?: string,
  ) {
    super(detail || "Failed to branch conversation.");
    this.name = "ThreadBranchError";
  }
}

export async function branchThreadFromTurn(
  threadId: string,
  input: BranchThreadFromTurnInput,
): Promise<ThreadBranchResponse> {
  const response = await fetchWithAuth(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/branches`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        message_id: input.messageId,
        message_ids: input.messageIds ?? [input.messageId],
        ...(input.title ? { title: input.title } : {}),
      }),
    },
  );

  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const { reason, detail } = (
      typeof body === "object" && body !== null ? body : {}
    ) as { reason?: unknown; detail?: unknown };
    throw new ThreadBranchError(
      typeof detail === "string" ? detail : "",
      response.status,
      typeof reason === "string" ? reason : undefined,
    );
  }

  return (await response.json()) as ThreadBranchResponse;
}

export async function patchThread(
  threadId: string,
  patch: { metadata: ThreadMetadataPatch } | { title: string },
): Promise<ThreadMetadataPatchResponse> {
  const response = await fetchWithAuth(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}`,
    {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(patch),
    },
  );

  if (!response.ok) {
    throw new Error(
      await readThreadAPIError(response, "Failed to update conversation."),
    );
  }

  return (await response.json()) as ThreadMetadataPatchResponse;
}

/**
 * Ask the Gateway to build this thread's sandbox now, ahead of its first turn.
 *
 * Fire-and-forget by contract: the build is an optimisation the person never
 * sees, so nothing here can reject. A failed request, a refused one, or a
 * deployment that cannot prewarm all mean the same thing -- the first turn
 * builds the sandbox itself, as it always did.
 */
export async function prewarmThreadWorkspace(threadId: string): Promise<void> {
  try {
    await fetchWithAuth(
      `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/workspace/prewarm`,
      { method: "POST" },
    );
  } catch {
    // Deliberately silent: see above.
  }
}

export async function compactThreadContext(
  threadId: string,
  options: CompactThreadContextOptions = {},
): Promise<ThreadCompactResponse> {
  const response = await fetchWithAuth(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/compact`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        force: true,
        ...(options.agentName ? { agent_name: options.agentName } : {}),
        ...(options.modelName ? { model_name: options.modelName } : {}),
      }),
      signal: options.signal,
    },
  );

  if (!response.ok) {
    throw new Error(
      await readThreadAPIError(response, "Failed to compact context."),
    );
  }

  return (await response.json()) as ThreadCompactResponse;
}
