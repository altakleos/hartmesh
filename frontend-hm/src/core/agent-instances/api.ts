import type { WorkPolicy } from "@/core/agents/types";
import { awaitAbortable } from "@/core/api/abort";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import type { ExecutionReason } from "@/core/features/api";
import { listQuery } from "@/core/memory/items";
import type {
  MemoryItemAnswer,
  MemoryList,
  MemoryListQuery,
  UserMemory,
} from "@/core/memory/types";

import type { SynthView } from "./synths";

export interface InstanceRole {
  id: string;
  name: string;
  description: string;
  soul: string;
  skills: string[];
  work_policy: WorkPolicy | null;
}

/** The synth a conversation is with. Its people are read on their own. */
export interface ConversationSynth {
  id: string;
  name: string;
  status: SynthView["status"];
  requester_id: string;
}

export interface LifecycleChange {
  operation_id: string;
  generation: number;
  action: "suspend" | "delete" | "restore" | "adopt";
  /** Both are sent with `adopt` and with nothing else. */
  brief?: string;
  settings?: Record<string, unknown>;
  only_if_idle?: boolean;
}

export interface LifecycleOperation {
  operation_id: string;
  generation: number;
  action: LifecycleChange["action"];
  complete: boolean;
  abandoned?: boolean;
  retry?: LifecycleChange;
}

export class InstanceApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public reason?: string,
    public executionReason?: string,
    public extra: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "InstanceApiError";
  }

  static fromResponse(status: number, payload: unknown): InstanceApiError {
    const body =
      typeof payload === "object" && payload !== null && !Array.isArray(payload)
        ? (payload as Record<string, unknown>)
        : {};
    const { reason, execution_reason: executionReason, ...extra } = body;
    return new InstanceApiError(
      status,
      typeof body.detail === "string"
        ? body.detail
        : `Agent operation failed (${status})`,
      typeof reason === "string" ? reason : undefined,
      typeof executionReason === "string" ? executionReason : undefined,
      extra,
    );
  }
}

function base(id?: string) {
  if (id && !/^[0-9a-f]{32}$/.test(id))
    throw new Error("Invalid instance identity");
  return `${getBackendBaseURL()}/api/agent-instances${id ? `/${id}` : ""}`;
}

export function instanceBaseURL(id?: string) {
  return base(id);
}

/** The server waits up to 30 seconds for a memory service to remove something. */
export const REMOVAL_LIMIT_MS = 40_000;

export async function request<T>(
  url: string,
  init?: RequestInit,
  limit = 20_000,
): Promise<T> {
  const signal = AbortSignal.any([
    AbortSignal.timeout(limit),
    ...(init?.signal ? [init.signal] : []),
  ]);
  const response = await awaitAbortable(
    fetch(url, { cache: "no-store", ...init, signal }),
    signal,
    (late) => {
      void late.body?.cancel().catch(() => undefined);
    },
  );
  if (response.status === 204) return undefined as T;
  const body: Promise<unknown> = response.json();
  // A proxy may deny a request without JSON. Preserve its HTTP status so a
  // file-status poll can retire when the current caller loses access.
  const payload = await awaitAbortable(
    response.ok ? body : body.catch(() => undefined),
    signal,
  );
  if (!response.ok)
    throw InstanceApiError.fromResponse(response.status, payload);
  return payload as T;
}

export function write<T>(
  url: string,
  method: string,
  body: unknown,
  signal?: AbortSignal,
  limit?: number,
) {
  return request<T>(
    url,
    {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    },
    limit,
  );
}

export function operationID() {
  return crypto.randomUUID().replaceAll("-", "");
}

export function removeUnfinished(id: string, signal?: AbortSignal) {
  return request<void>(base(id), { method: "DELETE", signal });
}

export function listInstanceRoles(signal?: AbortSignal) {
  return request<{ roles: InstanceRole[] }>(`${base()}/roles`, { signal });
}

export function renameInstance(
  id: string,
  generation: number,
  name: string,
  signal?: AbortSignal,
) {
  return write<SynthView>(base(id), "PATCH", { generation, name }, signal);
}

export function getInstanceLifecycle(id: string, signal?: AbortSignal) {
  return request<{ operations: LifecycleOperation[] }>(
    `${base(id)}/lifecycle`,
    { signal },
  );
}

export function changeInstanceLifecycle(
  id: string,
  body: LifecycleChange,
  signal?: AbortSignal,
) {
  return write<{
    instance: SynthView;
    complete: boolean;
    operation_id: string;
    space_released?: boolean;
  }>(
    `${base(id)}/lifecycle`,
    "POST",
    body,
    signal,
    body.action === "delete" ? REMOVAL_LIMIT_MS : undefined,
  );
}

export function createInstanceConversation(
  id: string,
  creationId: string,
  signal?: AbortSignal,
) {
  return write<{ thread_id: string }>(
    `${base(id)}/conversations`,
    "POST",
    { creation_id: creationId },
    signal,
  );
}

export function getConversationInstance(
  threadId: string,
  signal?: AbortSignal,
) {
  return request<{ instance: ConversationSynth | null }>(
    `${base()}/conversations/${encodeURIComponent(threadId)}/instance`,
    { signal },
  );
}

export function getInstanceMemory(id: string, signal?: AbortSignal) {
  return request<UserMemory>(`${base(id)}/memory`, { signal });
}

export function listInstanceMemoryItems(
  id: string,
  query: MemoryListQuery,
  signal?: AbortSignal,
) {
  return request<MemoryList>(`${base(id)}/memory/items?${listQuery(query)}`, {
    signal,
  });
}

export function createInstanceFact(
  id: string,
  content: string,
  signal?: AbortSignal,
) {
  return write<MemoryItemAnswer>(
    `${base(id)}/memory/facts?answer=item`,
    "POST",
    { content, category: "preference" },
    signal,
  );
}

export function deleteInstanceFact(
  id: string,
  factId: string,
  signal?: AbortSignal,
) {
  return request<MemoryItemAnswer>(
    `${base(id)}/memory/facts/${encodeURIComponent(factId)}?answer=item`,
    { method: "DELETE", signal },
  );
}

export function clearInstanceMemory(id: string, signal?: AbortSignal) {
  return request<unknown>(
    `${base(id)}/memory`,
    { method: "DELETE", signal },
    REMOVAL_LIMIT_MS,
  );
}

export function importInstanceMemory(
  id: string,
  document: unknown,
  signal?: AbortSignal,
) {
  return write<unknown>(
    `${base(id)}/memory/import`,
    "POST",
    { document },
    signal,
  );
}

export function abandonInstanceLifecycle(
  id: string,
  body: { generation: number; operation_id: string },
  signal?: AbortSignal,
) {
  return write<{ instance: SynthView; complete: true; abandoned: true }>(
    `${base(id)}/lifecycle/abandon`,
    "POST",
    body,
    signal,
  );
}

export type WorkPriority = "low" | "normal" | "high" | "urgent";
export type WorkSource = { kind: "space_file"; space_id: string; path: string };
export type VisibleWorkSource =
  | (WorkSource & {
      /** Chosen before the upgrade; only the owner opens it. */
      before_upgrade?: boolean;
    })
  | { kind: "unavailable" };
/** Files of a conversation that are copied to a new assignment. */
export interface ConversationFiles {
  thread_id: string;
  paths: string[];
}
export interface WorkAssignment {
  objective: string;
  success_criteria: string;
  responsibility?: string | null;
  priority?: WorkPriority;
  due_at?: string | null;
  review_required?: boolean;
  sources?: WorkSource[];
  /** Where a new assignment's words were taken from. */
  words_from?: (
    | { work_id: string; suggestion: true }
    | { thread_id: string }
  ) & {
    unaltered: ("words" | "done")[];
  };
}
export interface WorkRecord extends Omit<
  WorkAssignment,
  "sources" | "words_from"
> {
  question?: {
    purpose: "information" | "decision" | "review";
    asked_at: string;
    answered_at: string | null;
  };
  last_action?: "edit" | "reopen" | "changes_requested" | "decide";
  withdrawn_at?: string;
  human_input_request_id?: string | null;
  /** What made it at a set time; `time` names which one, once another came after it. */
  task?: { id: string; time: string | null };
  /** False while it is its giver's alone; null where the synth is private. */
  open_to_everyone?: boolean | null;
  giver_id?: string | null;
  /** Why it is in the reader's hands; null where it is not. */
  mine?: "giver" | "account-off" | "account-deleted" | null;
  /** Names how it ended, as long as that waits for the reader; without a set time only. */
  news_key?: string | null;
  /** In whose hands it is: its giver's, or the synth's owner's once the giver has left; null for nobody. */
  holder_id?: string | null;
  /** Only in the reply to a decision by somebody it is not in the hands of; see `Handed`. */
  started?: boolean;
  waits_for?: string | null;
  id: string;
  instance_id: string;
  creator_id: string;
  definition_revision: string;
  assignment_revision: number;
  revision: number;
  status: "open" | "blocked" | "submitted" | "completed" | "cancelled";
  progress: string;
  next_action: string;
  sources: VisibleWorkSource[];
  review_state: "none" | "pending" | "accepted" | "reported";
  outcome: {
    id: string;
    statement: string;
    evidence_revision: number;
    sources: VisibleWorkSource[];
  } | null;
  review: {
    actor_id: string;
    basis: "outcome_statement";
    accepted_at: string;
  } | null;
  blocker: {
    id: string;
    revision: number;
    kind: "information" | "decision";
    question: string;
    resolution?: { actor_id: string; statement: string };
  } | null;
  suggestion?: { id: string; statement: string } | null;
  attempt: {
    id: string;
    status:
      | "starting"
      | "running"
      | "stopping"
      | "uncertain"
      | "succeeded"
      | "failed"
      | "cancelled";
    /** The conversation the attempt ran in; none for a reader who may not open it. */
    thread_id?: string | null;
    /** Whether the reader may open the conversation the attempt ran in. */
    conversation_readable?: boolean;
    run_id?: string | null;
    activation_id?: string;
    activation_request?: WorkActivation;
    requester_id?: string;
    started_at?: string;
    /** Sent where its time came and nobody pressed anything. */
    by_schedule?: boolean;
    did_not_start?: boolean;
    /** Sent for one end only, to everybody who reads the assignment. */
    stop_reason?: "recursion_capped";
    candidate?: WorkRecord["outcome"];
    settled_at?: string | null;
    instance_generation?: number;
    workspace?: "starting" | "ready" | null;
    contained?: { reason: string; at: string } | null;
  } | null;
  execution_available: boolean;
  execution_reason?: ExecutionReason | null;
  availability: "explicit_activation" | "records_only" | "unavailable";
  needs_mandate_reconciliation: boolean;
  brief_changed_at?: string | null;
  current_contents: "not_checked";
  created_at: string;
  updated_at: string;
}
export interface WorkCommand extends Partial<WorkAssignment> {
  operation_id: string;
  expected_revision: number;
  expected_assignment_revision: number;
  action:
    | "edit"
    | "cancel"
    | "reopen"
    | "changes_requested"
    | "reconcile_mandate"
    | "reconcile_attempt"
    | "accept"
    | "input"
    | "decide";
  note?: string;
  outcome_id?: string;
  evidence_revision?: number;
  basis?: "outcome_statement";
  acknowledge_unchecked_sources?: boolean;
  blocker_id?: string;
  blocker_revision?: number;
  attempt_id?: string;
  containment_operation_id?: string;
  request_basis?: {
    id: string;
    revision: number;
    request_revision: number;
    response_ids: string[];
  };
}
export interface WorkEvent {
  id: string;
  actor_id: string;
  actor_kind: "human" | "nonhuman" | "host";
  action: string;
  revision: number;
  assignment_revision: number;
  created_at: string;
  note: string | null;
  report?: {
    statement?: string;
    sources?: VisibleWorkSource[];
    attempt_id?: string;
    run_id?: string;
    status?: string;
    reason?: string;
    attachment_id?: string;
  } | null;
  record: WorkRecord;
}
export interface WorkCapacity {
  max: number;
  in_use: number;
  running: {
    instance_id: string;
    instance_name: string;
    /** Null for one that only starts, and with tasks for one the reader cannot open. */
    work_id: string | null;
    objective: string | null;
    started_at: string | null;
    requester_id: string | null;
  }[];
}
function workBase(instance: string, work?: string) {
  if (work && !/^[0-9a-f]{32}$/.test(work))
    throw new Error("Invalid Work identity");
  return `${base(instance)}/work${work ? `/${work}` : ""}`;
}
export interface WorkPageRequest {
  state: "finished" | "unfinished";
  limit: number;
  cursor: string | null;
}
export function listWork(
  instance: string,
  { state, limit, cursor }: WorkPageRequest,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ state, limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  return request<{
    work: WorkRecord[];
    next_cursor?: string | null;
    total?: number;
    execution_available?: boolean;
    execution_reason?: ExecutionReason | null;
    availability?: "explicit_activation" | "unavailable";
    work_capacity?: WorkCapacity;
  }>(`${workBase(instance)}?${params}`, { signal });
}
export function getWork(instance: string, work: string, signal?: AbortSignal) {
  return request<WorkRecord>(workBase(instance, work), { signal });
}
export function delegateWork(
  instance: string,
  body: WorkAssignment & {
    operation_id: string;
    conversation_files?: ConversationFiles;
  },
  signal?: AbortSignal,
) {
  return write<WorkRecord>(workBase(instance), "POST", body, signal);
}
export function commandWork(
  instance: string,
  work: string,
  body: WorkCommand | WorkStopCommand,
  signal?: AbortSignal,
) {
  return write<WorkRecord>(
    `${workBase(instance, work)}/commands`,
    "POST",
    body,
    signal,
  );
}

export interface WorkStopCommand {
  operation_id: string;
  expected_revision: number;
  expected_assignment_revision: number;
  action: "stop";
  attempt_id: string;
  note?: string;
}
export interface WorkActivation {
  operation_id: string;
  expected_revision: number;
  expected_assignment_revision: number;
}
export function activateWork(
  instance: string,
  work: string,
  body: WorkActivation,
  signal?: AbortSignal,
) {
  return write<WorkRecord>(
    `${workBase(instance, work)}/activate`,
    "POST",
    body,
    signal,
  );
}
export function workHistory(
  instance: string,
  work: string,
  offset = 0,
  signal?: AbortSignal,
  limit = 50,
) {
  return request<{ events: WorkEvent[] }>(
    `${workBase(instance, work)}/history?limit=${limit}&offset=${offset}`,
    { signal },
  );
}
