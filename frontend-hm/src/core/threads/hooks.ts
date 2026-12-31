import type { AIMessage, Message, Run } from "@langchain/langgraph-sdk";
import type { ThreadsClient } from "@langchain/langgraph-sdk/client";
import { useStream } from "@langchain/langgraph-sdk/react";
import {
  type QueryClient,
  type InfiniteData,
  type QueryFilters,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import type { PromptInputMessage } from "@/components/ai-elements/prompt-input";

import { isAttachedPath } from "../agent-instances/attached-paths";
import {
  readRefusal,
  refusalSentence,
  takeRefusal,
  type Refusal,
} from "../agent-instances/errors";
import { cancelActiveThreadRun, getAPIClient } from "../api";
import { fetch } from "../api/fetcher";
import { lostReadRetry } from "../api/lost-read";
import {
  readReconnectRun,
  rememberReconnectRun,
} from "../api/reconnect-pointer";
import {
  observeSubmission,
  submissionErrorOrigin,
  type SubmissionOrigin,
} from "../api/submission-lifecycle";
import { observeThreadSearchFailure } from "../api/thread-search-observation";
import {
  parseArtifactDeliveryFailure,
  parseArtifactDeliveryUnverified,
  threadDeliveryQueryKey,
  useArtifactDeliveryContext,
} from "../artifact-delivery";
import { parseAuthError } from "../auth/types";
import { getBackendBaseURL } from "../config";
import { useFileActionLifetime } from "../file-areas/file-action-lifetime";
import {
  readStorageRefusal,
  type StorageRefusal,
} from "../file-areas/storage-state";
import { useI18n } from "../i18n/hooks";
import type { Translations } from "../i18n/locales";
import {
  extractHumanInputRequest,
  extractHumanInputResponse,
  type NetworkOutcome,
} from "../messages/human-input";
import { readModelFailure, resendTarget } from "../messages/model-failure";
import {
  applyMarks,
  readLine,
  updateMarks,
  type ModelLine,
  type ResponseMarks,
} from "../messages/model-line";
import {
  getMessageRunId,
  getTurnOutcome,
  parseRunStartTime,
  type TurnOutcome,
} from "../messages/run-duration";
import { canonicalSentIndex, type SentTurn } from "../messages/sent-turn";
import { getToolCalls } from "../messages/tool-calls";
import {
  hasContent,
  hasFinalAgentAnswer,
  hasToolCalls,
  isHiddenFromUIMessage,
  isUploadPlaceholderMessage,
  UPLOAD_PLACEHOLDER_ELEMENT,
  UPLOAD_PLACEHOLDER_ID_PREFIX,
} from "../messages/utils";
import type { FileInMessage } from "../messages/utils";
import type { ChoiceContext } from "../models/chat-choice";
import { MODELS_QUERY_KEY } from "../models/hooks";
import { isNoModelRefusal } from "../models/refusal";
import type { LocalSettings } from "../settings";
import { getThreadEffortOverride } from "../settings/store";
import { isSidecarThread, SIDECAR_METADATA_KEY } from "../sidecar/thread";
import { useSubtaskContext, useUpdateSubtask } from "../tasks/context";
import { liveSubtaskKey, taskEventToSubtaskUpdate } from "../tasks/lifecycle";
import { messageToStep } from "../tasks/steps";
import { parseTurnProgress, useTurnProgressContext } from "../turn-progress";
import type { UploadedFileInfo } from "../uploads";
import { promptInputFilePartToFile, uploadFiles } from "../uploads";

import {
  branchThreadFromTurn,
  fetchThreadTokenUsage,
  patchThread,
  type ThreadMetadataPatch,
} from "./api";
import { useFirstReply } from "./first-reply";
import { recentChatReadStatus } from "./recent-read-status";
import { runFlagsForContext } from "./run-context";
import {
  fetchRunInputState,
  isOpeningHuman,
  LIVE_RUN_INPUT_STATUSES,
  reconcileRunInputs,
  rememberUnsettledRunInputs,
  RunInputRequestError,
  runInputsKey,
  selectRunToFollow,
  submitRunInput,
  type RunInput,
  type RunInputMode,
} from "./run-inputs";
import {
  hasRenderedThreadStateUpdate,
  reduceThreadStateUpdates,
} from "./stream-state";
import {
  buildThreadsSearchQueryOptions,
  DEFAULT_THREAD_SEARCH_PARAMS,
  filterThreadSearchResults,
  type ThreadSearchParams,
} from "./thread-search-query";
import {
  retainThreadTokenUsagePlaceholder,
  threadTokenUsageQueryKey,
} from "./token-usage";
import type {
  AgentThread,
  AgentThreadState,
  ReplyIssue,
  RunMessage,
  ThreadTokenUsageResponse,
} from "./types";
import { THREAD_PINNED_METADATA_KEY } from "./utils";

export type ThreadStreamOptions = {
  threadId?: string | null | undefined;
  hiddenFromThreadLists?: boolean;
  displayThreadId?: string | null | undefined;
  agentInstanceId?: string | null;
  context: LocalSettings["context"];
  isMock?: boolean;
  onSend?: (threadId: string) => void;
  inlineSendFailures?: boolean | "no-model";
  conversationView?: boolean;
  replyInInterface?: boolean;
  firstReplyAccount?: string;
  onStart?: (threadId: string, runId: string) => void;
  /** Every admitted run; onStart retains its once-per-conversation behavior. */
  onAdmitted?: (
    threadId: string,
    runId: string,
    /** What the message told of the person's choice of a model; absent for a run not sent from here. */
    choice?: ChoiceContext["model_choice"],
  ) => void;
  onFinish?: (state: AgentThreadState) => void;
  /**
   * Queue/Steer for an active run, owned by this signed-in account. The page
   * passes it only when `GET /api/features` reports `run_inputs`; without it
   * the composer keeps its ordinary wait-while-streaming behaviour.
   */
  runInputs?: { account: string } | null;
};

const EMPTY_RUN_INPUTS: RunInput[] = [];
/** How long after a run ends the input list is still polled for its successor. */
export const RUN_INPUT_SETTLE_POLL_MS = 120_000;

export type SendMessageOptions = {
  /** Ordinary web composer submissions can request viewport alignment after admission. */
  keepSentMessageInView?: boolean;
  /** The caller shows any refusal before the run is admitted. */
  callerReportsAdmissionFailure?: boolean;
  /** Called when the submitted message is placed in the local conversation. */
  onVisible?: () => void;
  savedFiles?: FileInMessage[];
  conversationReferences?: string[];
  /** The composer's current catalog resolution, independent of settings effects. */
  modelContext?: Pick<
    LocalSettings["context"],
    "model_name" | "mode" | "reasoning_effort"
  >;
  additionalKwargs?: Record<string, unknown>;
  additionalInputMessages?: Message[];
  /**
   * Invoked exactly once when the server admits this send. It never fires
   * for a blocked or refused submission, so callers
   * can safely perform one-time cleanup (e.g. clearing quoted references)
   * without losing state when a concurrent send is dropped.
   */
  onSent?: () => void;
};

export class ThreadSubmissionStoppedBeforeReply extends Error {}

type PendingReplySubmission = {
  messageId: string;
  threadId: string;
  message: PromptInputMessage;
  context?: Record<string, unknown>;
  options?: SendMessageOptions;
};

export interface ThreadRunRefusal {
  sequence: number;
  threadId: string;
  phase: "upload" | "send";
  message?: PromptInputMessage;
  newThread: boolean;
  storageObservedAt?: number;
  refusal: StorageRefusal;
}

export interface AgentThreadRunRefusal {
  sequence: number;
  threadId: string;
  refusal: Refusal;
  requestId?: string;
  restore?: { text: string; files: FileInMessage[] };
}
const EMPTY_REFUSED_NETWORK_REQUESTS: ReadonlySet<string> = new Set();
function networkRequestId(kwargs: Record<string, unknown> | undefined) {
  const response = kwargs?.human_input_response;
  if (!response || typeof response !== "object" || Array.isArray(response))
    return undefined;
  const value = response as Record<string, unknown>;
  return value.source === "sandbox_network" &&
    typeof value.request_id === "string"
    ? value.request_id
    : undefined;
}
interface AgentSubmissionSource {
  text: string;
  files: FileInMessage[];
  baseline: Set<string | Message>;
}
function savedAgentAttachments(value: unknown): FileInMessage[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const file = item as Record<string, unknown>;
    return typeof file.filename === "string" &&
      isAttachedPath(file.path) &&
      typeof file.size === "number" &&
      Number.isSafeInteger(file.size) &&
      file.size >= 0 &&
      file.status === "uploaded"
      ? [
          {
            filename: file.filename,
            path: file.path,
            size: file.size,
            status: "uploaded" as const,
          },
        ]
      : [];
  });
}

export class ThreadSendNotAdmittedError extends Error {
  constructor() {
    super("A send or Stop is still awaiting confirmation.");
    this.name = "ThreadSendNotAdmittedError";
  }
}

type ThreadDeleteClient = {
  threads: {
    delete: (
      threadId: string,
      options?: { signal: AbortSignal },
    ) => Promise<unknown>;
    search: (query: Record<string, unknown>) => Promise<AgentThread[]>;
  };
};

type ThreadSidecarSearchClient = {
  threads: {
    search: (query: Record<string, unknown>) => Promise<AgentThread[]>;
  };
};

type RegeneratePrepareResponse = {
  input: Partial<AgentThreadState>;
  checkpoint: {
    checkpoint_ns: string;
    checkpoint_id: string;
    checkpoint_map: Record<string, unknown> | null;
  };
  metadata: Record<string, unknown>;
  target_run_id: string;
};

type EditRegeneratePrepareResponse = RegeneratePrepareResponse & {
  replacement_human_message_id: string;
  source_message_ids: string[];
};

export type PendingPreparedReplayMask = {
  kind: "regenerate" | "edit";
  targetRunId: string;
  supersededMessageIds: string[];
  replacementHumanMessageId?: string;
  onAdmissionRefused?: () => void;
};

export function hasToolResult(messages: Message[], toolName: string): boolean {
  const matchingToolCallIds = new Set<string>();
  for (const message of messages) {
    if (message.type !== "ai") {
      continue;
    }
    for (const toolCall of getToolCalls(message)) {
      if (toolCall.name === toolName && toolCall.id) {
        matchingToolCallIds.add(toolCall.id);
      }
    }
  }

  return messages.some(
    (message) =>
      message.type === "tool" &&
      (message.name === toolName ||
        matchingToolCallIds.has(message.tool_call_id)),
  );
}

export function buildThreadSubmitMessages({
  text,
  additionalKwargs,
  additionalInputMessages = [],
  savedFiles = [],
  filesForSubmit = [],
}: {
  text: string;
  additionalKwargs?: Record<string, unknown>;
  additionalInputMessages?: Message[];
  savedFiles?: FileInMessage[];
  filesForSubmit?: FileInMessage[];
}): Message[] {
  return [
    ...additionalInputMessages,
    {
      type: "human",
      content: [
        {
          type: "text",
          text,
        },
      ],
      additional_kwargs: {
        ...additionalKwargs,
        ...(savedFiles.length || filesForSubmit.length
          ? { files: [...savedFiles, ...filesForSubmit] }
          : {}),
      },
    } as Message,
  ];
}

// Stable identity for "no optimistic messages" so the merged-messages memo
// below is not invalidated by a fresh empty array on every render.
const EMPTY_MESSAGES: Message[] = [];
const EMPTY_RUN_MESSAGES: RunMessage[] = [];
const EMPTY_MESSAGE_IDENTITIES: readonly string[] = [];
const INJECTED_USER_MESSAGE_ID_SUFFIX = "__user";
// Thread-global feed position, attached by the backend to history rows and to
// `values` frame messages it has already persisted. Mirrors MESSAGE_SEQ_KEY in
// `deerflow/runtime/events/message_identity.py`.
const MESSAGE_SEQ_KEY = "deerflow_seq";

const EMPTY_THREAD_VALUES: AgentThreadState = {
  title: "",
  messages: [],
  artifacts: [],
  todos: [],
};

function isNonEmptyString(value: string | undefined): value is string {
  return typeof value === "string" && value.length > 0;
}

const SUMMARIZATION_MIDDLEWARE_UPDATE_KEYS = new Set([
  "SummarizationMiddleware.before_model",
  "DeerFlowSummarizationMiddleware.before_model",
]);

/** Thread-global feed position, when the backend has attached one. */
function messageSeq(message: Message): number | undefined {
  const seq = message.additional_kwargs?.[MESSAGE_SEQ_KEY];
  return typeof seq === "number" ? seq : undefined;
}

/** Give a message the feed position of the place it is drawn in, if known. */
function withSeq(message: Message, seq?: number): Message {
  if (messageSeq(message) === seq) return message;
  return {
    ...message,
    additional_kwargs: { ...message.additional_kwargs, [MESSAGE_SEQ_KEY]: seq },
  } as Message;
}

function messageIdentity(message: Message): string | undefined {
  // The journal and checkpoint share the task result's message id. A
  // provider can reuse its tool_call_id for an unrelated later dispatch.
  if (
    message.type === "tool" &&
    message.id &&
    (message.name === "task" ||
      message.additional_kwargs?.subagent_status !== undefined ||
      message.additional_kwargs?.subagent_pending === true)
  )
    return `message:${message.id}`;
  if (
    "tool_call_id" in message &&
    typeof message.tool_call_id === "string" &&
    message.tool_call_id.length > 0
  ) {
    return `tool:${message.tool_call_id}`;
  }
  if (typeof message.id === "string" && message.id.length > 0) {
    // DynamicContextMiddleware replaces the submitted HumanMessage(id=X) with
    // a hidden SystemMessage(id=X) and the real HumanMessage(id=X__user).
    // Treat those human copies as one UI message so a committed render ledger
    // cannot retain X beside the later checkpoint copy X__user.
    const messageId =
      message.type === "human" &&
      message.id.endsWith(INJECTED_USER_MESSAGE_ID_SUFFIX)
        ? message.id.slice(0, -INJECTED_USER_MESSAGE_ID_SUFFIX.length) ||
          message.id
        : message.id;
    return `message:${messageId}`;
  }
  return undefined;
}

type TurnMetadata = {
  model_line?: ModelLine;
  turn_duration?: number;
  turn_outcome?: TurnOutcome;
};

function rememberTurnMetadata(
  known: Map<string, TurnMetadata>,
  identity: string,
  message: Message,
) {
  const duration = message.additional_kwargs?.turn_duration;
  const outcome = getTurnOutcome(message.additional_kwargs?.turn_outcome);
  const line = readLine(message);
  if (typeof duration === "number" || outcome !== undefined || line) {
    known.set(identity, {
      ...known.get(identity),
      ...(line
        ? { model_line: message.additional_kwargs?.model_line as ModelLine }
        : {}),
      ...(typeof duration === "number" ? { turn_duration: duration } : {}),
      ...(outcome === undefined ? {} : { turn_outcome: outcome }),
    });
  }
}

function restoreTurnMetadata(message: Message, saved?: TurnMetadata): Message {
  if (!saved) return message;
  const current = message.additional_kwargs;
  const duration = current?.turn_duration ?? saved.turn_duration;
  const outcome = current?.turn_outcome ?? saved.turn_outcome;
  const line = current?.model_line ?? saved.model_line;
  if (
    duration === current?.turn_duration &&
    outcome === current?.turn_outcome &&
    line === current?.model_line
  )
    return message;
  return {
    ...message,
    additional_kwargs: {
      ...current,
      ...(line ? { model_line: line } : {}),
      ...(duration === undefined ? {} : { turn_duration: duration }),
      ...(outcome === undefined ? {} : { turn_outcome: outcome }),
    },
  } as Message;
}

function isFinalTaskResult(message: Message) {
  return (
    message.type === "tool" &&
    typeof message.additional_kwargs?.subagent_status === "string" &&
    message.additional_kwargs?.subagent_pending !== true
  );
}

function isPendingTaskReceipt(message: Message) {
  return (
    message.type === "tool" &&
    message.additional_kwargs?.subagent_pending === true
  );
}

function placeDeferredTaskResults(messages: Message[]): Message[] {
  if (!messages.some(isPendingTaskReceipt)) return messages;
  // A steered run answers a still-running task with a pending receipt, and
  // later in the same run with its final result under the same identity.
  // Once the final result is present the receipt is retired.
  const taskResultScope = (message: Message) => {
    // The message id names one execution. The two copies can name different
    // runs, as after a branch, so only results without an id need the run.
    if (message.id) return messageIdentity(message);
    const raw = getMessageRunId(message) ?? message.additional_kwargs?.run_id;
    return JSON.stringify([
      typeof raw === "string" ? raw : "",
      messageIdentity(message),
    ]);
  };
  // A person may steer the run before a deferred result arrives. Draw the
  // result in the receipt's slot so it stays with the original task card.
  // Preserve the raw rows for cursor paging and the receipt's feed position
  // for comparisons with a checkpoint from before the result was ready.
  const results = new Map<string | undefined, Message>();
  const slots = new Map<string | undefined, number>();
  messages.forEach((message, index) => {
    if (isFinalTaskResult(message)) {
      results.set(taskResultScope(message), message);
    } else if (isPendingTaskReceipt(message)) {
      slots.set(taskResultScope(message), index);
    }
  });
  if (!results.size) return messages;
  return messages.flatMap<Message>((message, index) => {
    if (!isFinalTaskResult(message) && !isPendingTaskReceipt(message))
      return message;
    const key = taskResultScope(message);
    const result = results.get(key);
    const slot = slots.get(key);
    if (!result || slot === undefined) return message;
    if (index !== slot) return [];
    return withSeq(result, messageSeq(message));
  });
}

/**
 * Seat results whose receipt only the live side still has. A deferred result
 * is saved further down the feed than its receipt, under the same id. While
 * the receipt's row is on an unloaded page, history shows the result behind
 * messages that the live order puts after the receipt. A message that history
 * places before something the receipt follows is not one of them: the live
 * copy of a turn's opening message can arrive after the run's first steps.
 */
function seatDeferredTaskResults(
  history: Message[],
  liveOrder: readonly (string | undefined)[],
): Message[] {
  const livePosition = new Map(
    liveOrder.map((identity, index) => [identity, index]),
  );
  const seated = [...history];
  for (const result of history.filter(isFinalTaskResult)) {
    const receipt = livePosition.get(messageIdentity(result));
    if (receipt === undefined) continue;
    const from = seated.indexOf(result);
    let to = from;
    for (let index = from - 1; index >= 0; index--) {
      const position = livePosition.get(messageIdentity(seated[index]!));
      if (position === undefined) continue;
      if (position < receipt) break;
      to = index;
    }
    if (to === from) continue;
    seated.splice(from, 1);
    seated.splice(to, 0, withSeq(result));
  }
  return seated;
}

function dedupeMessagesByIdentity(input: Message[]): Message[] {
  const messages = placeDeferredTaskResults(input);
  const lastIndexByIdentity = new Map<string, number>();
  const lastVisibleIndexByIdentity = new Map<string, number>();

  // This is a UI-display dedupe rule, not a general LangChain message-stream
  // contract. Hidden messages that share an identity with a visible message are
  // treated as control messages for this merged view; hidden messages carrying
  // independent tracing/task semantics should use a distinct id or a custom
  // stream/state channel instead of relying on message dedupe preservation.
  const preservedTurnMetadata = new Map<string, TurnMetadata>();
  messages.forEach((message, index) => {
    const identity = messageIdentity(message);
    if (identity) {
      lastIndexByIdentity.set(identity, index);
      if (!isHiddenFromUIMessage(message)) {
        lastVisibleIndexByIdentity.set(identity, index);
      }
      rememberTurnMetadata(preservedTurnMetadata, identity, message);
    }
  });

  return messages
    .filter((message, index) => {
      const identity = messageIdentity(message);
      if (!identity) {
        return true;
      }
      const visibleIndex = lastVisibleIndexByIdentity.get(identity);
      if (visibleIndex !== undefined) {
        return visibleIndex === index;
      }
      return lastIndexByIdentity.get(identity) === index;
    })
    .map((message) => {
      const identity = messageIdentity(message);
      return identity
        ? restoreTurnMetadata(message, preservedTurnMetadata.get(identity))
        : message;
    });
}

function dedupeRunMessagesByIdentity(messages: RunMessage[]): RunMessage[] {
  // Keep both phases until display reconciliation. The receipt anchors a
  // later result even when they were fetched on different history pages.
  const key = (row: RunMessage) => {
    const identity = messageIdentity(row.content);
    if (!identity) return;
    const phase = isPendingTaskReceipt(row.content) ? "pending" : "message";
    return JSON.stringify([row.run_id, phase, identity]);
  };
  const lastIndexByIdentity = new Map<string, number>();
  messages.forEach((row, index) => {
    const id = key(row);
    if (id) lastIndexByIdentity.set(id, index);
  });
  return messages.filter((row, index) => {
    const id = key(row);
    return !id || lastIndexByIdentity.get(id) === index;
  });
}

export function removeSetItems<T>(
  values: ReadonlySet<T>,
  itemsToRemove: Iterable<T>,
) {
  const next = new Set(values);
  for (const item of itemsToRemove) {
    next.delete(item);
  }
  return next;
}

export function buildVisibleHistoryMessages(
  messageRows: RunMessage[],
  supersededRunIds: ReadonlySet<string>,
) {
  const visibleRows = messageRows.filter(
    (message) => !supersededRunIds.has(message.run_id),
  );
  return dedupeMessagesByIdentity([
    // Carry the owning run_id onto the content message so historical subtask
    // cards can fetch their persisted step history on expand (#3779). run_id
    // lives on the RunMessage wrapper and would otherwise be dropped here.
    // seq rides along for the same reason: it is the thread-global position
    // this feed is ordered by, and merging needs it on the message itself to
    // place a checkpoint copy that falls outside the loaded window (#4666).
    ...visibleRows.map((message) => ({
      ...message.content,
      run_id: message.run_id,
      additional_kwargs: {
        ...message.content.additional_kwargs,
        [MESSAGE_SEQ_KEY]: message.seq,
      },
    })),
  ]);
}

/** When the journal recorded each loaded message, by its id. */
export function timesOfMessages(
  messageRows: RunMessage[],
): ReadonlyMap<string, number> {
  const times = new Map<string, number>();
  for (const row of messageRows) {
    const time = Date.parse(row.created_at);
    if (row.content.id && Number.isFinite(time))
      times.set(row.content.id, time);
  }
  return times;
}

export type ThreadMessagesPageResponse = {
  data: RunMessage[];
  has_more: boolean;
  next_before_seq: number | null;
};

function isValidThreadMessageSeq(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 1;
}

/**
 * Validate the sequence fields that history reconciliation and pagination use
 * as runtime identities. The static RunMessage type cannot protect this JSON
 * boundary from version skew or malformed responses.
 */
export function parseThreadMessagesPageResponse(
  value: unknown,
): ThreadMessagesPageResponse {
  if (typeof value !== "object" || value === null) {
    throw new Error("Thread history returned an invalid response.");
  }

  const data = Reflect.get(value, "data");
  const hasMore = Reflect.get(value, "has_more");
  const nextBeforeSeq = Reflect.get(value, "next_before_seq");
  if (!Array.isArray(data) || typeof hasMore !== "boolean") {
    throw new Error("Thread history returned an invalid response.");
  }

  const seenSeqs = new Set<number>();
  for (const row of data) {
    const seq =
      typeof row === "object" && row !== null
        ? Reflect.get(row, "seq")
        : undefined;
    if (!isValidThreadMessageSeq(seq)) {
      throw new Error("Thread history returned a row with an invalid seq.");
    }
    if (seenSeqs.has(seq)) {
      throw new Error("Thread history returned duplicate seq values.");
    }
    seenSeqs.add(seq);
  }

  if (
    (hasMore && !isValidThreadMessageSeq(nextBeforeSeq)) ||
    (!hasMore && nextBeforeSeq !== null)
  ) {
    throw new Error(
      "Thread history returned an invalid next_before_seq cursor.",
    );
  }

  return value as ThreadMessagesPageResponse;
}

export function getThreadHistoryNextPageParam(
  lastPage: ThreadMessagesPageResponse,
): number | undefined {
  if (!lastPage.has_more) {
    return undefined;
  }
  if (lastPage.next_before_seq === null) {
    console.warn(
      "Thread history returned has_more without next_before_seq; pagination cannot continue.",
    );
    return undefined;
  }
  return lastPage.next_before_seq;
}

export const threadHistoryQueryKey = (threadId: string) =>
  ["thread-messages", threadId] as const;

export function buildThreadMessagesPageUrl(
  baseUrl: string,
  threadId: string,
  beforeSeq?: number,
) {
  const normalizedBaseUrl = baseUrl.replace(/\/$/, "");
  const path = `/api/threads/${encodeURIComponent(threadId)}/messages/page`;
  const url = new URL(
    `${normalizedBaseUrl}${path}`,
    typeof window !== "undefined" ? window.location.origin : "http://localhost",
  );
  if (beforeSeq !== undefined) {
    url.searchParams.set("before_seq", String(beforeSeq));
  }
  return normalizedBaseUrl ? url.toString() : `${url.pathname}${url.search}`;
}

export function flattenThreadHistoryPages(
  pages: ThreadMessagesPageResponse[],
): RunMessage[] {
  return dedupeRunMessagesByIdentity(
    pages
      .slice()
      .reverse()
      .flatMap((page) => page.data),
  );
}

/**
 * Preserve rows that this client has already loaded while newest-first cursor
 * pages move forward during a long run.
 *
 * A background refetch recalculates every loaded page from the refreshed first
 * page. When older pages have not all been loaded yet, that can displace rows
 * which were visible a moment ago even though they still exist on the server.
 * Thread-global seq is the authoritative order; refreshed copies win without
 * moving their established position.
 */
export function reconcileThreadHistoryRows(
  previousRows: RunMessage[],
  currentRows: RunMessage[],
  isAuthoritativeComplete: boolean,
): RunMessage[] {
  const sourceRows = isAuthoritativeComplete
    ? currentRows
    : [...previousRows, ...currentRows];
  if (sourceRows.some((row) => !isValidThreadMessageSeq(row.seq))) {
    console.error(
      "Thread history reconciliation received an invalid sequence value.",
    );
    // Never skip an invalid row or feed it into Map/Array.sort: either choice
    // can silently lose or misorder messages. A failed refresh keeps the last
    // known-good snapshot; an invalid first snapshot degrades to server order.
    return previousRows.length > 0 ? previousRows : currentRows;
  }

  const rowsBySeq = new Map<number, RunMessage>();
  for (const row of sourceRows) {
    rowsBySeq.set(row.seq, row);
  }

  const reconciled = dedupeRunMessagesByIdentity(
    [...rowsBySeq.values()].sort((left, right) => left.seq - right.seq),
  );
  if (
    reconciled.length === previousRows.length &&
    reconciled.every((row, index) => row === previousRows[index])
  ) {
    return previousRows;
  }
  return reconciled;
}

function isLocalOptimistic(message: Message, optimistic: readonly Message[]) {
  return optimistic.some(
    (local) =>
      local === message || Boolean(local.id && local.id === message.id),
  );
}

export function mergeMessages(
  historyMessages: Message[],
  threadMessages: Message[],
  optimisticMessages: Message[],
  sentTurn?: SentTurn | null,
): Message[] {
  const savedTurnMetadata = new Map<string, TurnMetadata>();
  const savedRunIds = new Map<string, string>();
  for (const msg of historyMessages) {
    const identity = messageIdentity(msg);
    const runId = getMessageRunId(msg);
    if (identity && runId) {
      savedRunIds.set(identity, runId);
    }
    if (identity) rememberTurnMetadata(savedTurnMetadata, identity, msg);
  }

  const live = dedupeMessagesByIdentity(threadMessages);
  const history = dedupeMessagesByIdentity(historyMessages);
  const canonical = live.some(isPendingTaskReceipt)
    ? seatDeferredTaskResults(history, live.map(messageIdentity))
    : history;
  const canonicalByIdentity = new Map(
    canonical.flatMap((message) => {
      const identity = messageIdentity(message);
      return identity ? [[identity, message] as const] : [];
    }),
  );
  const replacementByIdentity = new Map<string, Message>();
  // This uses the same identity-anchor weaving shape as
  // resolveTransientHistoryBridge, but intentionally remains separate: live
  // messages may replace canonical copies and identity-less entries survive.
  const beforeAnchor = new Map<string, Message[]>();
  let pending: Message[] = [];
  let lastAnchorIdentity: string | undefined;

  // Lower bound of the history page window that is currently loaded. A live
  // message whose seq is below it belongs before everything on screen, which
  // is knowledge the anchor weaving below cannot reach: the anchor only says
  // "earlier than this row", and after compaction the nearest anchor can sit
  // deep inside the window (#4666 — measured at row 25 of 50).
  const canonicalMinSeq = canonical.reduce<number | undefined>(
    (min, message) => {
      const seq = messageSeq(message);
      return seq !== undefined && (min === undefined || seq < min) ? seq : min;
    },
    undefined,
  );
  const beforeWindow: Message[] = [];

  // Split off what the feed places before the loaded window BEFORE the anchor
  // walk rather than inside it. A summarized checkpoint can share no identity
  // at all with the loaded page — compaction keeps only this run's recent tail,
  // while the page on screen was fetched turns earlier — and the anchor loop
  // then never runs. That is exactly when a rescued early turn most needs its
  // seq: user submits, waits without reloading, compaction fires, and the
  // message is appended to the tail instead (#4666).
  const liveInWindow: Message[] = [];
  for (const message of live) {
    const seq = messageSeq(message);
    if (
      seq !== undefined &&
      canonicalMinSeq !== undefined &&
      seq < canonicalMinSeq
    ) {
      beforeWindow.push(message);
    } else {
      liveInWindow.push(message);
    }
  }

  // A summarized checkpoint is not necessarily a contiguous history suffix:
  // middleware may retain protected prompt/input messages at the front and a
  // recent tail at the back. Treat every shared identity as an ordering anchor,
  // replacing the canonical copy in place. New live messages are woven before
  // the next shared anchor (or after the last one), so a protected early input
  // can never be moved to the tail by global last-copy deduplication.
  for (const message of liveInWindow) {
    const identity = messageIdentity(message);
    const canonicalMessage = identity
      ? canonicalByIdentity.get(identity)
      : undefined;
    if (!identity || !canonicalMessage) {
      pending.push(message);
      continue;
    }

    // A summarized checkpoint may start with a protected message whose true
    // canonical position is separated from this anchor by unloaded pages —
    // rescued dynamic-context messages are the common case. Its position
    // relative to this anchor is still known (both the checkpoint and
    // seq-sorted history place it earlier), so it is woven in before the
    // anchor like any other live-only segment. Dropping it instead was how a
    // user's own question disappeared from a long thread once the first
    // history page no longer reached back to it (#4666): a collapsed unloaded
    // gap is recoverable by paging, a discarded message is not.
    if (pending.length > 0) {
      beforeAnchor.set(identity, [
        ...(beforeAnchor.get(identity) ?? []),
        ...pending,
      ]);
    }
    pending = [];
    lastAnchorIdentity = identity;

    // A checkpoint can still contain the pending receipt after the journal
    // has saved the result. Keep its position as an anchor but never demote
    // that result, even when the checkpoint lacks the journal's run metadata.
    if (isPendingTaskReceipt(message) && isFinalTaskResult(canonicalMessage))
      continue;

    // A hidden checkpoint control must not replace a visible user turn.
    if (
      !isHiddenFromUIMessage(message) ||
      isHiddenFromUIMessage(canonicalMessage)
    ) {
      replacementByIdentity.set(identity, message);
    }
  }

  let canonicalAndLive: Message[];
  if (!lastAnchorIdentity) {
    canonicalAndLive = [...canonical, ...liveInWindow];
  } else {
    canonicalAndLive = [];
    for (const message of canonical) {
      const identity = messageIdentity(message);
      if (identity) {
        canonicalAndLive.push(...(beforeAnchor.get(identity) ?? []));
      }
      const replacement = identity
        ? replacementByIdentity.get(identity)
        : undefined;
      canonicalAndLive.push(replacement ?? message);
    }
    // A trailing live-only segment is known to come after the last shared
    // anchor, but that anchor may not be the end of canonical history (for
    // example, another client may have persisted newer rows). Preserve the
    // canonical source order before appending the live tail.
    canonicalAndLive.push(...pending);
  }

  const merged = dedupeMessagesByIdentity([
    ...[...beforeWindow].sort(
      (left, right) => (messageSeq(left) ?? 0) - (messageSeq(right) ?? 0),
    ),
    ...canonicalAndLive,
    ...optimisticMessages,
  ]);

  const withRunMetadata = merged.map((message) => {
    const identity = messageIdentity(message);
    if (!identity) {
      return message;
    }
    const runId = getMessageRunId(message) ?? savedRunIds.get(identity);
    const withTurnMetadata = restoreTurnMetadata(
      message,
      savedTurnMetadata.get(identity),
    );
    if (runId && !getMessageRunId(message)) {
      const restored = { ...withTurnMetadata, run_id: runId };
      return restored;
    }
    return withTurnMetadata;
  });
  // Either the journal or the SDK checkpoint can reach the display first.
  // Local rows cannot confirm one another. A server ID may resemble a local ID.
  if (
    sentTurn?.runId &&
    optimisticMessages.some(
      (message) => message.id === sentTurn.optimisticId,
    ) &&
    canonicalSentIndex(withRunMetadata, sentTurn, (message) =>
      isLocalOptimistic(message, optimisticMessages) ? undefined : message,
    ) >= 0
  ) {
    return withRunMetadata.filter(
      (message) => message.id !== sentTurn.optimisticId,
    );
  }
  return withRunMetadata;
}

/**
 * Keep messages from a locally submitted turn behind that turn's user input.
 * LangGraph `messages-tuple` events can publish the first AI/tool steps before
 * canonical history contains the user message. Those steps are not part of the
 * pre-submit baseline, so move only that visible pending segment behind the
 * first new human message without disturbing established history or hidden
 * checkpoint controls. The caller keeps the baseline after stream completion
 * because the SDK may retain its transient event order until the next submit.
 */
export function restoreLocalTurnMessageOrder(
  messages: Message[],
  baselineMessageIdentities: ReadonlySet<string>,
): Message[] {
  const pendingHumanIndex = messages.findIndex((message) => {
    const identity = messageIdentity(message);
    return (
      message.type === "human" &&
      !isHiddenFromUIMessage(message) &&
      identity !== undefined &&
      !baselineMessageIdentities.has(identity)
    );
  });
  if (pendingHumanIndex <= 0) {
    return messages;
  }

  const stablePrefix: Message[] = [];
  const earlyPendingSteps: Message[] = [];
  for (const message of messages.slice(0, pendingHumanIndex)) {
    const identity = messageIdentity(message);
    const isVisiblePendingStep =
      (message.type === "ai" || message.type === "tool") &&
      !isHiddenFromUIMessage(message) &&
      identity !== undefined &&
      !baselineMessageIdentities.has(identity);
    if (isVisiblePendingStep) {
      earlyPendingSteps.push(message);
    } else {
      stablePrefix.push(message);
    }
  }
  if (earlyPendingSteps.length === 0) {
    return messages;
  }

  return [
    ...stablePrefix,
    messages[pendingHumanIndex]!,
    ...earlyPendingSteps,
    ...messages.slice(pendingHumanIndex + 1),
  ];
}

/**
 * Reconnect/reload counterpart of {@link restoreLocalTurnMessageOrder}.
 *
 * After a mid-run page reload the local-turn baseline is empty, so the local
 * restore never runs — yet the same ordering race still applies: replayed
 * `messages-tuple` steps can reach the merged list before the turn's human
 * message (the retained replay buffer may even have dropped it), and the
 * live-only human is then woven in before the next shared history anchor,
 * leaving steps of the SAME run above the user message they belong to.
 *
 * Canonical history is seq-sorted, so a visible AI/tool step sitting above
 * the last visible human while another message of the same run sits below it
 * (a "same-run sandwich") is provably misplaced. Run_id-less steps are
 * live-only (history rows always carry run_id) and are attributable to the
 * reconnected run only when a run_id-less step also follows the human.
 *
 * Only steps after the last terminal assistant answer (visible content, no
 * tool calls) in the segment are candidates: such an answer completes the
 * turn that owns it, so everything up to it belongs to a finished turn and
 * must keep its position even when run_ids are absent or uniform across
 * turns (branch-seeded history, mocked feeds). A still-streaming text step
 * can look like a terminal answer before its tool call arrives (#4304); it
 * then stays above the human until canonical history heals the order — an
 * accepted transient, far safer than pulling a completed turn's answer
 * below the next user message. A resent turn after an interrupted run and
 * pagination orphans from older turns (#4399) fail the checks as well and
 * are left untouched. When an interrupted turn and the next turn share one
 * synthetic run_id, the previous human anchor plus the missing terminal
 * answer makes step ownership ambiguous, so that layout is also preserved.
 *
 * An instruction sent into a running reply joins steps of its own run that
 * are already above it, so only the message that opened the run is considered.
 * A step whose feed position precedes the message's is never misplaced.
 */
export function restoreReconnectedTurnMessageOrder(
  messages: Message[],
): Message[] {
  let humanIndex = -1;
  for (let index = messages.length - 1; index >= 0; index--) {
    if (isOpeningHuman(messages[index])) {
      humanIndex = index;
      break;
    }
  }
  if (humanIndex <= 0) {
    return messages;
  }

  // Only the segment since the previous visible human can belong to the
  // active turn; older turns are anchored by their own human message.
  let segmentStart = 0;
  for (let index = humanIndex - 1; index >= 0; index--) {
    const message = messages[index];
    if (message?.type === "human" && !isHiddenFromUIMessage(message)) {
      segmentStart = index + 1;
      break;
    }
  }
  if (segmentStart >= humanIndex) {
    return messages;
  }

  // A terminal assistant answer completes the turn that owns it. Only steps
  // after the last such boundary can belong to the active turn.
  let candidateStart = segmentStart;
  for (let index = segmentStart; index < humanIndex; index++) {
    const message = messages[index]!;
    if (
      message.type === "ai" &&
      !isHiddenFromUIMessage(message) &&
      hasContent(message) &&
      !hasToolCalls(message)
    ) {
      candidateStart = index + 1;
    }
  }

  const previousHumanRunId =
    segmentStart > 0 ? getMessageRunId(messages[segmentStart - 1]!) : undefined;
  const hasUniformRunIdSincePreviousHuman =
    previousHumanRunId !== undefined &&
    messages
      .slice(segmentStart - 1)
      .every(
        (message) =>
          isHiddenFromUIMessage(message) ||
          getMessageRunId(message) === previousHumanRunId,
      );
  if (candidateStart === segmentStart && hasUniformRunIdSincePreviousHuman) {
    return messages;
  }

  const runIdsAfter = new Set<string>();
  let hasLiveOnlyStepAfter = false;
  for (const message of messages.slice(humanIndex + 1)) {
    const runId = getMessageRunId(message);
    if (runId) {
      runIdsAfter.add(runId);
    } else if (
      (message.type === "ai" || message.type === "tool") &&
      !isHiddenFromUIMessage(message)
    ) {
      hasLiveOnlyStepAfter = true;
    }
  }

  const humanSeq = messageSeq(messages[humanIndex]!);
  const misplacedSteps: Message[] = [];
  const stablePrefix = messages.slice(0, candidateStart);
  for (const message of messages.slice(candidateStart, humanIndex)) {
    const isVisibleStep =
      (message.type === "ai" || message.type === "tool") &&
      !isHiddenFromUIMessage(message);
    const seq = messageSeq(message);
    const precedesHuman =
      seq !== undefined && humanSeq !== undefined && seq < humanSeq;
    const runId = getMessageRunId(message);
    if (
      isVisibleStep &&
      !precedesHuman &&
      ((runId !== undefined && runIdsAfter.has(runId)) ||
        (runId === undefined && hasLiveOnlyStepAfter))
    ) {
      misplacedSteps.push(message);
    } else {
      stablePrefix.push(message);
    }
  }
  if (misplacedSteps.length === 0) {
    return messages;
  }

  return [
    ...stablePrefix,
    messages[humanIndex]!,
    ...misplacedSteps,
    ...messages.slice(humanIndex + 1),
  ];
}

/**
 * Keep a run-scoped ledger of every visible message that reached a committed
 * UI frame. Live checkpoint windows can roll forward between two
 * summarization events; replacing this ledger with only the newest window
 * would make the intervening steps impossible to rescue at the next
 * RemoveMessage(ALL).
 *
 * The newest visible copy wins by identity without moving its established
 * position. Explicitly superseded messages are removed so regeneration cannot
 * revive an answer that the UI intentionally hid.
 */
export function mergeRenderedMessageLedger(
  previouslyRenderedMessages: Message[],
  visibleMessages: Message[],
  supersededMessageIds: ReadonlySet<string> = new Set<string>(),
): Message[] {
  const isEligible = (message: Message) =>
    messageIdentity(message) !== undefined &&
    (!message.id || !supersededMessageIds.has(message.id));
  const retainedPrevious =
    supersededMessageIds.size === 0
      ? previouslyRenderedMessages.filter(
          (message) => messageIdentity(message) !== undefined,
        )
      : previouslyRenderedMessages.filter(isEligible);
  const eligibleVisibleMessages = visibleMessages.filter(isEligible);
  if (retainedPrevious.length === 0) {
    return eligibleVisibleMessages;
  }
  return mergeMessages(retainedPrevious, eligibleVisibleMessages, []);
}

/**
 * Derive the live turns that context summarization is about to drop and that
 * therefore need a short-lived visual bridge until run-event history catches up.
 *
 * Summarization emits `RemoveMessage(ALL)` + a hidden summary + the retained
 * tail. Everything in the current live thread that is absent from the retained
 * visible window is being removed; we keep those (minus the summary control
 * messages already tracked) so the UI can still show the full conversation
 * (#3825). Comparing identities instead of slicing at the first retained
 * message also handles a protected early input followed by a recent tail.
 */
export function computeSummarizationTransientMessages(
  currentMessages: Message[],
  summarizationMessages: Message[],
  summarizedMessageIds: ReadonlySet<string>,
  previouslyRenderedMessages: Message[] = EMPTY_MESSAGES,
): Message[] {
  const retainedVisibleIdentities = new Set(
    summarizationMessages
      .filter((message) => message.type !== "remove")
      .filter((message) => !isHiddenFromUIMessage(message))
      .map(messageIdentity)
      .filter(isNonEmptyString),
  );

  // Updates can outrun React while the SDK applies RemoveMessage(ALL). In that
  // case currentMessages may already be the retained post-compaction window
  // even though the previous committed UI frame still showed the removed
  // processing steps. Use that frame as the chronological base, then overlay
  // fresher live copies. This rescues only messages the user actually saw and
  // preserves the unloaded-history-gap protection in the bridge resolver.
  const captureMessages =
    previouslyRenderedMessages.length > 0
      ? mergeMessages(previouslyRenderedMessages, currentMessages, [])
      : currentMessages;
  const moved: Message[] = [];
  for (const message of captureMessages) {
    const identity = messageIdentity(message);
    if (identity && retainedVisibleIdentities.has(identity)) {
      continue;
    }
    if (!summarizedMessageIds.has(message.id ?? "")) {
      moved.push(message);
    }
  }
  return moved;
}

/**
 * Overlay messages rescued from context summarization on top of the
 * (possibly stale) visible history so the merged view never drops them.
 *
 * Background (#3825): after summarization the backend removes every live
 * message (`RemoveMessage(ALL)`) while canonical run events can still be
 * waiting for the journal flush/refetch lifecycle. Reading the captured turns
 * from a synchronous transient buffer keeps the merge correct during that gap.
 *
 * Canonical history is cursor-paginated from newest to oldest. A rescued turn
 * can therefore be older than the first row in the currently loaded page even
 * though both came from the same pre-compression checkpoint. ``bridgeOrder``
 * retains identities that canonical history has already confirmed so missing
 * rescued turns can be inserted next to an overlapping anchor instead of being
 * blindly appended after the newest page. Canonical copies always win.
 */
export function resolveTransientHistoryBridge(
  canonicalHistory: Message[],
  transientMessages: Message[],
  bridgeOrder: readonly string[] = transientMessages
    .map(messageIdentity)
    .filter(isNonEmptyString),
  previouslyRenderedOrder: readonly string[] = EMPTY_MESSAGE_IDENTITIES,
): Message[] {
  if (transientMessages.length === 0) {
    return canonicalHistory;
  }
  // The receipt itself may already have left the buffer: history holds its id.
  const visibleHistory = seatDeferredTaskResults(canonicalHistory, bridgeOrder);
  const presentIdentities = new Set(
    visibleHistory.map(messageIdentity).filter(isNonEmptyString),
  );
  const missing = transientMessages.filter((message) => {
    const identity = messageIdentity(message);
    // Identity-less messages are intentionally skipped: without a stable
    // identity they cannot be matched against history to drain or dedupe, so
    // overlaying them would risk a permanent duplicate. Canonical history will
    // surface them after the run journal is flushed and the page refetches.
    return identity !== undefined && !presentIdentities.has(identity);
  });
  if (missing.length === 0) {
    return visibleHistory;
  }

  const missingByIdentity = new Map(
    missing.flatMap((message) => {
      const identity = messageIdentity(message);
      return identity ? [[identity, message] as const] : [];
    }),
  );
  // This mirrors mergeMessages' identity-anchor weaving shape, but transient
  // messages never replace canonical copies and identity-less entries are
  // intentionally excluded to avoid permanent duplicates.
  const beforeAnchor = new Map<string, Message[]>();
  const emittedMissingIdentities = new Set<string>();
  const previouslyRenderedIndex = new Map(
    previouslyRenderedOrder.map((identity, index) => [identity, index]),
  );
  let pending: Message[] = [];
  let lastAnchorIdentity: string | undefined;
  let hasCanonicalAnchor = false;

  for (const identity of bridgeOrder) {
    if (presentIdentities.has(identity)) {
      if (pending.length > 0) {
        if (hasCanonicalAnchor) {
          beforeAnchor.set(identity, [
            ...(beforeAnchor.get(identity) ?? []),
            ...pending,
          ]);
        } else {
          const anchorRenderIndex = previouslyRenderedIndex.get(identity);
          if (anchorRenderIndex !== undefined) {
            const safeRenderedPrefix = pending
              .filter((message) => {
                const pendingIdentity = messageIdentity(message);
                const renderIndex = pendingIdentity
                  ? previouslyRenderedIndex.get(pendingIdentity)
                  : undefined;
                return (
                  renderIndex !== undefined && renderIndex < anchorRenderIndex
                );
              })
              .sort((left, right) => {
                const leftIndex =
                  previouslyRenderedIndex.get(messageIdentity(left) ?? "") ??
                  Number.MAX_SAFE_INTEGER;
                const rightIndex =
                  previouslyRenderedIndex.get(messageIdentity(right) ?? "") ??
                  Number.MAX_SAFE_INTEGER;
                return leftIndex - rightIndex;
              });
            if (safeRenderedPrefix.length > 0) {
              beforeAnchor.set(identity, safeRenderedPrefix);
            }
          }
        }
      }
      // The prefix before the first loaded anchor has no trustworthy position:
      // cursor pages containing its intervening history may not be loaded yet.
      // The sole exception is a prefix whose exact relative position was
      // already committed to the previous UI frame.
      pending = [];
      hasCanonicalAnchor = true;
      lastAnchorIdentity = identity;
      continue;
    }
    const message = missingByIdentity.get(identity);
    if (message && !emittedMissingIdentities.has(identity)) {
      pending.push(message);
      emittedMissingIdentities.add(identity);
    }
  }

  // No bridge identity overlaps canonical history. This is the original
  // persistence-gap case: loaded history is older and the rescued live turns
  // belong after it.
  if (!lastAnchorIdentity) {
    return [...visibleHistory, ...missing];
  }

  // A candidate added before its ordering snapshot (or carrying an identity
  // absent from that snapshot) cannot be anchored. Keep it in capture order at
  // the trailing edge of the anchored bridge rather than dropping it.
  for (const message of missing) {
    const identity = messageIdentity(message);
    if (identity && !emittedMissingIdentities.has(identity)) {
      pending.push(message);
      emittedMissingIdentities.add(identity);
    }
  }

  const resolved: Message[] = [];
  for (const message of visibleHistory) {
    const identity = messageIdentity(message);
    if (identity) {
      resolved.push(...(beforeAnchor.get(identity) ?? []));
    }
    resolved.push(message);
    if (identity === lastAnchorIdentity) {
      resolved.push(...pending);
    }
  }
  return resolved;
}

export function mergeTransientHistoryBridge(
  currentBridge: Message[],
  capturedMessages: Message[],
): Message[] {
  const merged = dedupeMessagesByIdentity(currentBridge);
  const indexByIdentity = new Map<string, number>();
  merged.forEach((message, index) => {
    const identity = messageIdentity(message);
    if (identity) {
      indexByIdentity.set(identity, index);
    }
  });

  for (const captured of dedupeMessagesByIdentity(capturedMessages)) {
    const identity = messageIdentity(captured);
    const existingIndex = identity ? indexByIdentity.get(identity) : undefined;
    if (existingIndex === undefined) {
      if (identity) {
        indexByIdentity.set(identity, merged.length);
      }
      merged.push(captured);
      continue;
    }

    const existing = merged[existingIndex];
    if (
      existing &&
      (!isHiddenFromUIMessage(captured) || isHiddenFromUIMessage(existing))
    ) {
      // Refresh the buffered snapshot without moving its first-known
      // chronological position. Repeated compression can recapture protected
      // prefix messages before a newer tail.
      merged[existingIndex] = captured;
    }
  }
  return merged;
}

/**
 * Preserve the complete checkpoint-relative identity order independently from
 * bridge candidates. Confirmed candidates are pruned from the render buffer,
 * but their identities remain useful as non-rendering pagination anchors.
 */
export function mergeTransientHistoryBridgeOrder(
  currentOrder: readonly string[],
  capturedMessages: Message[],
): readonly string[] {
  const capturedOrder = dedupeMessagesByIdentity(capturedMessages)
    .map(messageIdentity)
    .filter(isNonEmptyString);
  // Clone lazily and return the input when nothing is appended: this runs per
  // render while the bridge is active, and a fresh array would invalidate the
  // coalesced render memo on every chunk (#4409 Phase 1).
  let merged: string[] | null = null;
  const seen = new Set(currentOrder);
  for (const identity of capturedOrder) {
    if (!seen.has(identity)) {
      seen.add(identity);
      (merged ??= [...currentOrder]).push(identity);
    }
  }
  return merged ?? currentOrder;
}

export function resolveThreadTransientHistoryBridge(
  visibleHistory: Message[],
  transientMessages: Message[],
  bridgeThreadId: string | null,
  currentThreadId: string | null | undefined,
  bridgeOrder?: readonly string[],
  previouslyRenderedOrder?: readonly string[],
): Message[] {
  if (!bridgeThreadId || bridgeThreadId !== currentThreadId) {
    return visibleHistory;
  }
  return resolveTransientHistoryBridge(
    visibleHistory,
    transientMessages,
    bridgeOrder,
    previouslyRenderedOrder,
  );
}

/**
 * Drop transient-buffer entries that canonical history has already
 * absorbed. This keeps the buffer a transient bridge across the async gap
 * rather than a second long-lived source of truth — otherwise a stale copy
 * could resurrect a message that history later filtered out (e.g. a superseded
 * or regenerated run).
 */
export function pruneConfirmedTransientMessages(
  transientMessages: Message[],
  visibleHistory: Message[],
): Message[] {
  if (transientMessages.length === 0) {
    return transientMessages;
  }
  const confirmedIdentities = new Set(
    visibleHistory.map(messageIdentity).filter(isNonEmptyString),
  );
  return transientMessages.filter((message) => {
    const identity = messageIdentity(message);
    return !identity || !confirmedIdentities.has(identity);
  });
}

/**
 * Human-message baseline for a prepared replay (regenerate / edit).
 *
 * A replay masks the turn it supersedes, so those messages leave the live
 * message list the moment the mask is applied. Baselining on the pre-mask count
 * means the replacement only ever restores the count instead of exceeding it,
 * and the optimistic copy is never recognised as confirmed. That matters for
 * the first turn of a thread, where the runtime re-keys the replacement message
 * so identity comparison cannot stand in for the count either.
 */
export function countHumanMessagesExcludingSuperseded(
  messages: Message[],
  supersededMessageIds: readonly string[],
): number {
  const superseded = new Set(supersededMessageIds);
  return messages.filter(
    (message) =>
      message.type === "human" && (!message.id || !superseded.has(message.id)),
  ).length;
}

export function getVisibleOptimisticMessages(
  optimisticMessages: Message[],
  previousHumanMessageCount: number,
  currentHumanMessageCount: number,
): Message[] {
  if (
    optimisticMessages.some((message) => message.type === "human") &&
    currentHumanMessageCount > previousHumanMessageCount
  ) {
    return [];
  }
  return optimisticMessages;
}

/**
 * The optimistic list once the upload has finished: the person's message now
 * carries the uploaded files, and the "Uploading files…" placeholder is gone.
 * The placeholder's job is the upload; keeping it until the server's first
 * update meant a spinner that lied for as long as a cold sandbox took to
 * start, and it hid the run's own stage label behind it.
 */
export function optimisticMessagesAfterUpload(
  optimisticMessages: Message[],
  uploadedFiles: FileInMessage[],
): Message[] {
  return optimisticMessages
    .filter((message) => !isUploadPlaceholderMessage(message))
    .map((message) =>
      message.type === "human"
        ? {
            ...message,
            additional_kwargs: {
              ...message.additional_kwargs,
              files: uploadedFiles,
            },
          }
        : message,
    );
}

export function areOptimisticMessagesConfirmed(
  optimisticMessages: Message[],
  persistedMessages: Message[],
): boolean {
  const optimisticIdentities = optimisticMessages
    .map(messageIdentity)
    .filter(isNonEmptyString);
  if (optimisticIdentities.length === 0) {
    return false;
  }
  const persistedIdentities = new Set(
    persistedMessages.map(messageIdentity).filter(isNonEmptyString),
  );
  return optimisticIdentities.every((identity) =>
    persistedIdentities.has(identity),
  );
}

export function getSummarizationMiddlewareMessages(
  data: unknown,
): Message[] | undefined {
  if (typeof data !== "object" || data === null) {
    return undefined;
  }

  for (const [key, update] of Object.entries(data)) {
    if (!SUMMARIZATION_MIDDLEWARE_UPDATE_KEYS.has(key)) {
      continue;
    }
    if (typeof update !== "object" || update === null) {
      continue;
    }

    const messages = Reflect.get(update, "messages");
    if (Array.isArray(messages)) {
      return [...messages] as Message[];
    }
  }

  return undefined;
}

export const STREAM_RENDER_COALESCE_MS = 80;

export type CoalesceDecision =
  | { action: "flush-now" }
  | { action: "schedule"; delayMs: number }
  | { action: "wait" };

/**
 * Decide how an incoming stream update reaches the rendered snapshot: flush
 * immediately once a full interval has elapsed (leading edge), otherwise
 * schedule exactly one trailing flush for the interval remainder. Unlike a
 * debounce, the delay never extends past the interval, so a dense stream can
 * never starve rendering.
 */
export function decideCoalesce(
  nowMs: number,
  lastFlushMs: number,
  intervalMs: number,
  hasPendingTimer: boolean,
): CoalesceDecision {
  if (nowMs - lastFlushMs >= intervalMs) {
    return { action: "flush-now" };
  }
  if (hasPendingTimer) {
    return { action: "wait" };
  }
  return { action: "schedule", delayMs: intervalMs - (nowMs - lastFlushMs) };
}

/**
 * While a run is streaming, expose the messages array as a snapshot that
 * updates at most once per interval instead of once per SSE chunk, so the
 * merge/group/render pipeline runs per frame budget rather than per token
 * (#4409 Phase 1). When the stream is idle the latest array passes straight
 * through, keeping non-stream updates immediate.
 */
function sameMessageArray(a: Message[], b: Message[]): boolean {
  return (
    a === b ||
    (a.length === b.length && a.every((message, index) => message === b[index]))
  );
}

export function useCoalescedStreamMessages(
  messages: Message[],
  isStreaming: boolean,
  intervalMs: number = STREAM_RENDER_COALESCE_MS,
): Message[] {
  // `null` means "no snapshot belongs to the current stream": the live array is
  // returned until the leading-edge flush lands, so a snapshot left over from an
  // earlier stream can never be painted. This hook outlives thread switches (the
  // chat page deliberately avoids re-mounting, see its `onStart` comment), so a
  // retained snapshot would otherwise be another thread's messages.
  const [snapshot, setSnapshot] = useState<Message[] | null>(null);
  const latestRef = useRef(messages);
  latestRef.current = messages;
  // Monotonic clock: a wall-clock step (NTP, sleep/wake) between two reads
  // would otherwise be added to the remaining interval and stall the flush for
  // the length of the jump. -Infinity means "never flushed", so the first
  // update of a stream always takes the leading edge.
  const lastFlushRef = useRef(Number.NEGATIVE_INFINITY);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Every publication goes through the shallow-equality guard: inputs whose
  // identity churns without content change (the SDK getter mints fresh arrays)
  // must not re-trigger renders, or this effect would setState-loop.
  const publish = useCallback(() => {
    setSnapshot((previous) =>
      previous !== null && sameMessageArray(previous, latestRef.current)
        ? previous
        : latestRef.current,
    );
  }, []);

  const clearPendingFlush = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!isStreaming) {
      clearPendingFlush();
      // Drop the flush baseline so the leading edge is per stream rather than
      // per hook instance: a run starting within one interval of the previous
      // one must not have its first frame deferred. Dropping the snapshot with
      // it costs one render per stream end, versus one per idle message change
      // if the snapshot were instead kept in sync while nothing reads it.
      lastFlushRef.current = Number.NEGATIVE_INFINITY;
      setSnapshot((previous) => (previous === null ? previous : null));
      return;
    }
    const now = performance.now();
    const decision = decideCoalesce(
      now,
      lastFlushRef.current,
      intervalMs,
      timerRef.current !== null,
    );
    if (decision.action === "flush-now") {
      // A trailing timer can still be armed here: timers fire late under
      // main-thread load, which is exactly when a chunk overtakes one. Leaving
      // it would publish a second time and slip the next interval forward.
      clearPendingFlush();
      lastFlushRef.current = now;
      publish();
    } else if (decision.action === "schedule") {
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        // Read the clock again: timers fire late under load, and the next
        // interval must start from the real flush.
        lastFlushRef.current = performance.now();
        publish();
      }, decision.delayMs);
    }
  }, [messages, isStreaming, intervalMs, publish, clearPendingFlush]);

  useEffect(
    () => () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
      }
    },
    [],
  );

  return isStreaming && snapshot !== null ? snapshot : messages;
}

function mergeRunCreatedThread(
  snapshot: AgentThread,
  cached: AgentThread,
): AgentThread {
  return {
    ...snapshot,
    ...cached,
    metadata: { ...snapshot.metadata, ...cached.metadata },
    values: { ...snapshot.values, ...cached.values },
  };
}

export function upsertThreadInSearchCache(
  queryClient: QueryClient,
  thread: AgentThread,
) {
  queryClient.setQueriesData(
    {
      queryKey: ["threads", "search"],
      exact: false,
    },
    (oldData: Array<AgentThread> | undefined) => {
      if (!oldData) {
        return [thread];
      }

      const existingIndex = oldData.findIndex(
        (t) => t.thread_id === thread.thread_id,
      );
      if (existingIndex === -1) {
        return [thread, ...oldData];
      }

      return oldData.map((t, index) => {
        if (index !== existingIndex) {
          return t;
        }
        return mergeRunCreatedThread(thread, t);
      });
    },
  );
}

export function upsertThreadInInfiniteCache(
  queryClient: QueryClient,
  thread: AgentThread,
) {
  queryClient.setQueriesData(
    {
      queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      exact: false,
    },
    (oldData: InfiniteData<AgentThread[]> | undefined) => {
      if (!oldData) {
        return oldData;
      }

      const merged = oldData.pages.map((page) =>
        page.map((t) =>
          t.thread_id === thread.thread_id
            ? mergeRunCreatedThread(thread, t)
            : t,
        ),
      );

      const exists = merged.some((page) =>
        page.some((t) => t.thread_id === thread.thread_id),
      );
      if (exists) {
        return { ...oldData, pages: merged };
      }

      const firstPage = merged[0] ?? [];
      const restPages = merged.slice(1);
      return {
        ...oldData,
        pages: [[thread, ...firstPage], ...restPages],
      };
    },
  );
}

export function invalidateStoppedThreadCaches(
  queryClient: QueryClient,
  threadId: string | null | undefined,
  isMock = false,
) {
  void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
  void queryClient.invalidateQueries({
    queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
  });

  if (!threadId || isMock) {
    return;
  }

  void queryClient.invalidateQueries({ queryKey: runInputsKey(threadId) });

  void queryClient.invalidateQueries({ queryKey: ["thread", threadId] });
  void queryClient.invalidateQueries({
    queryKey: threadHistoryQueryKey(threadId),
  });
  void queryClient.invalidateQueries({
    queryKey: ["thread", "metadata", threadId, isMock],
  });
  void queryClient.invalidateQueries({
    queryKey: threadTokenUsageQueryKey(threadId),
  });
  // A replay gap is exactly the case where this client may have missed the
  // delivery frame for a turn it can no longer hear about, so the durable
  // verdict has to be re-read rather than served from the answer cached before
  // that turn ran.
  void queryClient.invalidateQueries({
    queryKey: threadDeliveryQueryKey(threadId),
  });
}

export const STOP_THREAD_FINALIZATION_REFETCH_DELAY_MS = 1500;

function scheduleStoppedThreadFinalizationRefetch(
  queryClient: QueryClient,
  threadId: string | null | undefined,
  isMock = false,
) {
  if (isMock) {
    return;
  }
  globalThis.setTimeout(() => {
    invalidateStoppedThreadCaches(queryClient, threadId, isMock);
  }, STOP_THREAD_FINALIZATION_REFETCH_DELAY_MS);
}

export async function stopThreadAndInvalidateCaches(
  queryClient: QueryClient,
  stop: () => Promise<void> | void,
  threadId: string | null | undefined,
  isMock = false,
) {
  try {
    if (threadId && !isMock) await cancelActiveThreadRun(threadId);
    await stop();
  } finally {
    invalidateStoppedThreadCaches(queryClient, threadId, isMock);
    scheduleStoppedThreadFinalizationRefetch(queryClient, threadId, isMock);
  }
}

function getStreamErrorMessage(error: unknown): string {
  if (typeof error === "string" && error.trim()) {
    return error;
  }
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  if (typeof error === "object" && error !== null) {
    const message = Reflect.get(error, "message");
    if (typeof message === "string" && message.trim()) {
      return message;
    }
    const nestedError = Reflect.get(error, "error");
    if (nestedError instanceof Error && nestedError.message.trim()) {
      return nestedError.message;
    }
    if (typeof nestedError === "string" && nestedError.trim()) {
      return nestedError;
    }
  }
  return "Request failed.";
}

/** A refused replay of someone else's message reads as that, in the reader's language. */
async function preparedReplayError(
  response: Response,
  t: Translations,
  fallback?: string,
) {
  const body: unknown = await response
    .clone()
    .json()
    .catch(() => null);
  const reason =
    typeof body === "object" && body !== null && "reason" in body
      ? body.reason
      : undefined;
  return new Error(
    reason === "not-your-message"
      ? t.synths.refusals["not-your-message"]
      : (fallback ?? (await readResponseErrorMessage(response))),
  );
}

async function readResponseErrorMessage(
  response: Response,
  fallback = "Request failed.",
) {
  try {
    const data = await response.json();
    if (typeof data?.detail === "string" && data.detail.trim()) {
      return data.detail;
    }
  } catch {
    // Use the fallback below when the response body is not JSON.
  }
  return response.statusText || fallback;
}

function getHttpStatus(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null) {
    return undefined;
  }

  const status = Reflect.get(error, "status");
  if (typeof status === "number") {
    return status;
  }

  const response = Reflect.get(error, "response");
  if (typeof response === "object" && response !== null) {
    const responseStatus = Reflect.get(response, "status");
    if (typeof responseStatus === "number") {
      return responseStatus;
    }
  }

  return undefined;
}

/** Whether the last answer of a finished run is a failed one. */
export function endsInModelFailure(messages: readonly Message[]): boolean {
  const answers = messages.filter((message) => message.type === "ai");
  return readModelFailure(answers.at(-1)?.additional_kwargs) !== null;
}

export type ComposerSendFailure =
  | "busy"
  | "signed-out"
  // Signed out because access was turned off: the sign-in link says so.
  | "access-off"
  // The same for a new link, which ends every session.
  | "new-link"
  | "offline"
  | "no-model"
  | "other";

/** The chat client's error keeps the refused response's body as ``text``. */
function refusedSendFailure(error: unknown): ComposerSendFailure {
  let body: unknown;
  try {
    body = JSON.parse(String(Reflect.get(error as object, "text")));
  } catch {
    // No reason to carry.
  }
  const { code } = parseAuthError(body);
  if (code === "new_link") return "new-link";
  return code === "account_disabled" ? "access-off" : "signed-out";
}

export function classifyComposerSendFailure(
  error: unknown,
): ComposerSendFailure {
  if (isNoModelRefusal(error)) return "no-model";
  const status = getHttpStatus(error);
  if (status === 401) return refusedSendFailure(error);
  if (
    status === 409 &&
    /another run is active|run already active|run in progress/i.test(
      getStreamErrorMessage(error),
    )
  )
    return "busy";
  if (
    (status !== undefined && status >= 500) ||
    (status === undefined &&
      /Unable to connect|Failed to fetch|NetworkError|network error|Load failed/i.test(
        getStreamErrorMessage(error),
      ))
  ) {
    return "offline";
  }
  return "other";
}

export function getStreamErrorToastMessage(
  error: unknown,
  t: Translations,
): string {
  if (
    typeof error === "object" &&
    error !== null &&
    (Reflect.get(error, "name") === "SandboxCapacityExceededError" ||
      Reflect.get(error, "code") === "SANDBOX_CAPACITY_EXCEEDED")
  ) {
    return t.conversation.sandboxBusy;
  }
  if (isNoModelRefusal(error)) return t.chatModels.noModel;
  const status = getHttpStatus(error);
  if (status !== undefined && status >= 500 && status < 600) {
    return t.conversation.streamServerError(status);
  }
  return getStreamErrorMessage(error);
}

function isThreadMissingError(error: unknown): boolean {
  const status = getHttpStatus(error);
  // Treat 403 like 404 here to avoid disclosing whether an inaccessible thread
  // exists.
  return status === 403 || status === 404;
}

export function useThreadStream({
  threadId,
  agentInstanceId,
  displayThreadId,
  hiddenFromThreadLists = false,
  context,
  isMock,
  onSend,
  inlineSendFailures = false,
  conversationView = false,
  replyInInterface = false,
  firstReplyAccount,
  onStart,
  onAdmitted,
  onFinish,
  runInputs: runInputOwner,
}: ThreadStreamOptions) {
  const { t } = useI18n();
  const { remember: rememberFirstReply } = useFirstReply(
    isMock ? undefined : firstReplyAccount,
    false,
  );
  const agentBound = useRef(agentInstanceId);
  agentBound.current = agentInstanceId;
  const [agentRunRefusal, setAgentRunRefusal] =
    useState<AgentThreadRunRefusal | null>(null);
  const [refusedNetworkByConversation, setRefusedNetworkByConversation] =
    useState<ReadonlyMap<string, ReadonlySet<string>>>(() => new Map());
  const [expiredByConversation, setExpiredByConversation] = useState<
    ReadonlyMap<string, ReadonlySet<string>>
  >(() => new Map());
  const currentViewThreadId = displayThreadId ?? threadId ?? null;
  const currentViewThreadIdRef = useRef(currentViewThreadId);
  currentViewThreadIdRef.current = currentViewThreadId;
  const [composerFailure, setComposerFailure] = useState<{
    threadId: string | null;
    kind: ComposerSendFailure;
  } | null>(null);
  const clearComposerSendFailure = useCallback(
    () => setComposerFailure(null),
    [],
  );
  const reportAdmissionFailure = useCallback(
    (error: unknown, target: string | null) => {
      if (
        !inlineSendFailures ||
        target !== currentViewThreadIdRef.current ||
        (inlineSendFailures === "no-model" && !isNoModelRefusal(error))
      )
        return false;
      setComposerFailure({
        threadId: target,
        kind: classifyComposerSendFailure(error),
      });
      return true;
    },
    [inlineSendFailures],
  );
  const viewOwner = useRef({
    threadId: currentViewThreadId,
    agent: agentInstanceId,
    active: true,
  });
  if (
    viewOwner.current.threadId !== currentViewThreadId ||
    viewOwner.current.agent !== agentInstanceId
  )
    viewOwner.current = {
      threadId: currentViewThreadId,
      agent: agentInstanceId,
      active: true,
    };
  useEffect(() => {
    const owned = viewOwner.current;
    owned.active = true;
    return () => {
      owned.active = false;
    };
  }, [currentViewThreadId, agentInstanceId]);
  const [composerTurn, setComposerTurn] = useState<{
    owner: typeof viewOwner.current;
    turn: SentTurn;
  } | null>(null);
  const [stoppedBeforeReply, setStoppedBeforeReply] = useState<{
    owner: typeof viewOwner.current;
    submission: PendingReplySubmission;
  } | null>(null);
  // Optimistic messages shown before the server stream responds.
  const [optimisticMessages, setOptimisticMessages] = useState<Message[]>([]);
  const [optimisticThreadId, setOptimisticThreadId] = useState<string | null>(
    null,
  );
  const [liveMessagesThreadId, setLiveMessagesThreadId] = useState<
    string | null
  >(null);
  const [pendingSupersededRunIds, setPendingSupersededRunIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const [pendingSupersededMessageIds, setPendingSupersededMessageIds] =
    useState<ReadonlySet<string>>(() => new Set());
  const [isUploading, setIsUploading] = useState(false);
  const [runRefusal, setRunRefusal] = useState<ThreadRunRefusal | null>(null);
  const refusalSequence = useRef(0);
  const pendingSend = useRef<
    | (Omit<ThreadRunRefusal, "refusal"> & {
        accepted: boolean;
        reported: boolean;
        callerReportsAdmissionFailure: boolean;
        beforeReply?: PendingReplySubmission;
        agentSource?: AgentSubmissionSource;
        networkRequestId?: string;
        failure?: unknown;
        admission: Promise<void>;
        settleAdmission: () => void;
        runId?: string;
        retired: boolean;
      })
    | null
  >(null);
  const sentChoice = useRef<ChoiceContext["model_choice"]>(undefined);
  const admittedSubmissions = useRef(
    new Map<string, NonNullable<typeof pendingSend.current>>(),
  );
  useEffect(
    () => () => {
      const pending = pendingSend.current;
      if (pending) {
        pending.retired = true;
        pending.settleAdmission();
      }
    },
    [],
  );
  const [stoppingThreadId, setStoppingThreadId] = useState<string | null>(null);
  const stoppingThreadIdRef = useRef<string | null>(null);
  // Track the thread ID that is currently streaming to handle thread changes during streaming
  const [onStreamThreadId, setOnStreamThreadId] = useState(() => threadId);
  // Ref to track current thread ID across async callbacks without causing re-renders,
  // and to allow access to the current thread id in onUpdateEvent
  const threadIdRef = useRef<string | null>(threadId ?? null);
  const startedRef = useRef(false);
  const pendingPreparedReplayRef = useRef<PendingPreparedReplayMask | null>(
    null,
  );
  const listeners = useRef({
    onSend,
    onStart,
    onAdmitted,
    onFinish,
  });
  const announcedRuns = useRef(new Set<string>());
  useEffect(() => {
    announcedRuns.current.clear();
  }, [currentViewThreadId]);

  const {
    messages: history,
    networkOutcomes: savedNetworkOutcomes,
    messageTimes,
    hasMore: hasMoreHistory,
    loadMore: loadMoreHistory,
    loading: isHistoryLoading,
    initialFailure: historyLoadFailed,
  } = useThreadHistory(onStreamThreadId ?? "", {
    enabled: !isMock,
    initialReadDeadline: conversationView,
    pendingSupersededRunIds,
  });

  useEffect(() => {
    if (
      firstReplyAccount &&
      history.some(
        (message) =>
          message.type === "ai" &&
          getTurnOutcome(message.additional_kwargs?.turn_outcome) ===
            "finished" &&
          hasFinalAgentAnswer([message]),
      )
    ) {
      rememberFirstReply();
    }
  }, [firstReplyAccount, history, rememberFirstReply]);

  // Keep listeners ref updated with latest callbacks
  useEffect(() => {
    listeners.current = { onSend, onStart, onAdmitted, onFinish };
  }, [onSend, onStart, onAdmitted, onFinish]);

  useEffect(() => {
    const normalizedThreadId = threadId ?? null;
    if (!normalizedThreadId) {
      // Reset when the UI moves back to a brand new unsaved thread.
      startedRef.current = false;
      setOnStreamThreadId(normalizedThreadId);
    } else {
      setOnStreamThreadId(normalizedThreadId);
    }
    threadIdRef.current = normalizedThreadId;
  }, [threadId]);

  const handleStreamStart = useCallback((_threadId: string, _runId: string) => {
    threadIdRef.current = _threadId;
    setOptimisticThreadId((currentOptimisticThreadId) => {
      const currentView = currentViewThreadIdRef.current;
      if (
        currentOptimisticThreadId &&
        (currentOptimisticThreadId === currentView ||
          currentOptimisticThreadId === _threadId)
      ) {
        return _threadId;
      }
      return currentOptimisticThreadId;
    });
    setLiveMessagesThreadId((currentLiveMessagesThreadId) => {
      const currentView = currentViewThreadIdRef.current;
      if (
        currentLiveMessagesThreadId &&
        (currentLiveMessagesThreadId === currentView ||
          currentLiveMessagesThreadId === _threadId)
      ) {
        return _threadId;
      }
      return currentLiveMessagesThreadId;
    });
    const admissionKey = JSON.stringify([_threadId, _runId]);
    if (!announcedRuns.current.has(admissionKey)) {
      announcedRuns.current.add(admissionKey);
      const choice = sentChoice.current;
      sentChoice.current = undefined;
      listeners.current.onAdmitted?.(_threadId, _runId, choice);
    }
    if (!startedRef.current) {
      listeners.current.onStart?.(_threadId, _runId);
      startedRef.current = true;
    }
    setOnStreamThreadId(_threadId);
  }, []);

  const queryClient = useQueryClient();
  const recordStorageRefusal = useCallback(
    (
      error: unknown,
      phase?: "upload" | "send",
      meta?: { run_id: string; thread_id: string },
      captured?: SubmissionOrigin,
    ) => {
      const refusal = readStorageRefusal(error);
      if (!refusal) return false;
      const origin =
        captured ??
        submissionErrorOrigin(error) ??
        (meta ? admittedSubmissions.current.get(meta.run_id) : undefined);
      if (origin && (origin.retired || origin !== pendingSend.current))
        return true;
      const pending = origin ? pendingSend.current : null;
      if (pending) pending.failure = error;
      const failedThreadId =
        pending?.threadId ??
        meta?.thread_id ??
        threadIdRef.current ??
        currentViewThreadIdRef.current;
      if (!failedThreadId || failedThreadId !== currentViewThreadIdRef.current)
        return true;
      if (pending?.reported) return true;
      if (pending) pending.reported = true;
      const sequence = pending?.sequence ?? ++refusalSequence.current;
      const storageObservedAt = Math.max(
        0,
        ...queryClient
          .getQueryCache()
          .findAll({ queryKey: ["features"] })
          .map((query) => query.state.dataUpdatedAt),
      );
      setRunRefusal((previous) =>
        previous?.sequence === sequence
          ? previous
          : {
              sequence,
              threadId: failedThreadId,
              phase: phase ?? pending?.phase ?? "send",
              message: pending?.message,
              newThread: pending?.newThread === true && !pending.accepted,
              storageObservedAt,
              refusal,
            },
      );
      void queryClient.invalidateQueries({ queryKey: ["features"] });
      return true;
    },
    [queryClient],
  );
  const recordAgentRefusal = useCallback(
    (
      error: unknown,
      phase: "send" | "stop" = "send",
      meta?: { thread_id: string; run_id: string },
      captured?: SubmissionOrigin,
    ) => {
      if (!agentBound.current) return false;
      const origin =
        captured ??
        submissionErrorOrigin(error) ??
        (meta ? admittedSubmissions.current.get(meta.run_id) : undefined);
      if (origin && (origin.retired || origin !== pendingSend.current))
        return true;
      const pending = origin ? pendingSend.current : null;
      const failedThreadId =
        pending?.threadId ??
        meta?.thread_id ??
        threadIdRef.current ??
        currentViewThreadIdRef.current;
      if (!failedThreadId || failedThreadId !== currentViewThreadIdRef.current)
        return true;
      const cached = takeRefusal(failedThreadId);
      // A conversation can have a leftover frame from a previous run.
      // Before admission only this submission's HTTP refusal closes a card.
      const staleNetworkFrame =
        !meta &&
        (cached?.reason === "network-request-expired" ||
          cached?.reason === "network-allow-unapplied");
      const refusal =
        phase === "stop"
          ? { reason: "operation-failed", extra: {} }
          : ((staleNetworkFrame ? null : cached) ?? readRefusal(error));
      if (!refusal || !refusalSentence(refusal, "conversation")) return false;
      if (pending?.reported) return true;
      if (pending) {
        pending.reported = true;
        pending.failure = error;
      }
      const source = pending?.agentSource;
      const output =
        source &&
        pending.accepted &&
        messagesRef.current.some(
          (message) =>
            message.type === "ai" &&
            !source.baseline.has(messageIdentity(message) ?? message) &&
            !isUploadPlaceholderMessage(message) &&
            (hasContent(message) || hasToolCalls(message)),
        );
      const restore =
        source && !output && phase !== "stop"
          ? { text: source.text, files: source.files }
          : undefined;
      if (pending) pending.agentSource = undefined;
      const expired = refusal.reason === "network-request-expired";
      const request =
        refusal.reason === "not-owner" || expired
          ? pending?.networkRequestId
          : undefined;
      if (request) {
        const key = JSON.stringify([agentBound.current, failedThreadId]);
        const remember = expired
          ? setExpiredByConversation
          : setRefusedNetworkByConversation;
        remember((previous) => {
          const next = new Map(previous);
          next.set(key, new Set([...(previous.get(key) ?? []), request]));
          return next;
        });
      }
      setAgentRunRefusal({
        sequence: pending?.sequence ?? ++refusalSequence.current,
        threadId: failedThreadId,
        refusal,
        ...(request ? { requestId: request } : {}),
        ...(restore ? { restore } : {}),
      });
      void queryClient.invalidateQueries({ queryKey: ["conversation-agent"] });
      return true;
    },
    [queryClient],
  );
  const { tasksRef, setTasks } = useSubtaskContext();
  const updateSubtask = useUpdateSubtask();
  const { recordFailure: recordDeliveryFailure } = useArtifactDeliveryContext();
  const { record: recordTurnProgress, clear: clearTurnProgress } =
    useTurnProgressContext();

  const clearPreparedReplayMasks = useCallback(
    (replay: PendingPreparedReplayMask | null) => {
      if (!replay) {
        return;
      }
      setPendingSupersededRunIds((current) =>
        removeSetItems(current, [replay.targetRunId]),
      );
      setPendingSupersededMessageIds((current) =>
        removeSetItems(current, replay.supersededMessageIds),
      );
      if (pendingPreparedReplayRef.current === replay) {
        pendingPreparedReplayRef.current = null;
      }
    },
    [],
  );

  // Runs this view has streamed, finished or stopped. A queued input's run is
  // joined only when it is none of these, so a run's own finish frame is
  // never replayed while the input list still reports it active.
  const [recoveryRun, setRecoveryRun] = useState<{
    threadId: string;
    runId: string;
    owner: typeof viewOwner.current;
  } | null>(null);
  const [replyIssues, setReplyIssues] = useState<
    Record<string, ReplyIssue & { threadId: string }>
  >({});
  const lastInterruptedRun = useRef<string | null>(null);
  const recordReplyIssue = useCallback(
    (threadId: string, runId: string, kind: ReplyIssue["kind"]) => {
      if (
        !conversationView ||
        !viewOwner.current.active ||
        currentViewThreadIdRef.current !== threadId
      )
        return;
      const anchorId = renderedMessageSnapshotRef.current.lastVisibleHumanId;
      setReplyIssues((current) =>
        current[runId]?.kind === kind
          ? current
          : {
              ...current,
              [runId]: {
                threadId,
                runId,
                kind,
                anchorId: current[runId]?.anchorId ?? anchorId,
              },
            },
      );
    },
    [conversationView],
  );
  const streamedRunIdsRef = useRef(new Set<string>());
  // The run the stream carries now, and the run the retry notice was shown for.
  const streamRunRef = useRef<string | null>(null);
  const retryNoticeRunRef = useRef<string | null>(null);
  const [liveMarks, setLiveMarks] = useState<{
    owner: typeof viewOwner.current;
    marks: ResponseMarks;
  }>();
  const responseMarks =
    liveMarks?.owner === viewOwner.current ? liveMarks.marks : undefined;
  const alternate = useRef(false);
  const thread = useStream<AgentThreadState>({
    client: getAPIClient(isMock),
    assistantId: "lead_agent",
    threadId: onStreamThreadId,
    reconnectOnMount: true,
    fetchStateHistory: { limit: 1 },
    // Batch stream updates received in the same macrotask without adding a
    // fixed debounce interval that could delay a continuously active stream.
    // Coalesce same-tick stream events into one React notification. Only the
    // boolean tier is safe: the SDK's numeric tier is a trailing debounce that
    // starves UI updates while chunks keep arriving faster than the window.
    // Keep explicit: SDK types claim @default true, but runtime uses throttle ?? false.
    throttle: true,
    onCreated(meta) {
      streamedRunIdsRef.current.add(meta.run_id);
      streamRunRef.current = meta.run_id;
      const origin = admittedSubmissions.current.get(meta.run_id);
      if (origin && (origin.retired || origin !== pendingSend.current)) return;
      if (pendingSend.current && origin !== pendingSend.current) return;
      if (
        currentViewThreadIdRef.current &&
        meta.thread_id !== currentViewThreadIdRef.current
      )
        return;
      handleStreamStart(meta.thread_id, meta.run_id);
      if (!isMock)
        setRecoveryRun({
          threadId: meta.thread_id,
          runId: meta.run_id,
          owner: viewOwner.current,
        });
      if (!hiddenFromThreadLists) {
        const now = new Date().toISOString();
        const snapshot: AgentThread = {
          thread_id: meta.thread_id,
          created_at: now,
          updated_at: now,
          metadata: context.agent_name
            ? { agent_name: context.agent_name }
            : {},
          status: "busy",
          values: {
            title: t.pages.newChat,
            messages: [],
            artifacts: [],
          },
          interrupts: {},
        };
        upsertThreadInSearchCache(queryClient, snapshot);
        upsertThreadInInfiniteCache(queryClient, snapshot);
      }
      if (context.agent_name && !isMock) {
        void getAPIClient()
          .threads.update(meta.thread_id, {
            metadata: { agent_name: context.agent_name },
          })
          .catch(() => ({}));
      }
    },
    onUpdateEvent(data, { mutate }) {
      if (hasRenderedThreadStateUpdate(data)) {
        mutate((previous) => reduceThreadStateUpdates(previous, data) ?? {});
      }

      const _messages = getSummarizationMiddlewareMessages(data);
      if (_messages && _messages.length >= 2) {
        for (const m of _messages) {
          // Backward-compat shim: pre-PR2 threads may still carry a synthetic
          // HumanMessage(name="summary") from the old summarization path. New
          // threads keep the summary in ThreadState.summary_text instead.
          if (m.name === "summary" && m.type === "human") {
            summarizedRef.current?.add(m.id ?? "");
          }
        }
        const transientMessages = computeSummarizationTransientMessages(
          messagesRef.current,
          _messages,
          summarizedRef.current ?? new Set<string>(),
          renderedMessageSnapshotRef.current.threadId === threadIdRef.current
            ? renderedMessageSnapshotRef.current.messages
            : EMPTY_MESSAGES,
        );
        transientHistoryOrderRef.current = mergeTransientHistoryBridgeOrder(
          transientHistoryOrderRef.current,
          transientMessages,
        );
        transientHistoryBridgeRef.current = mergeTransientHistoryBridge(
          transientHistoryBridgeRef.current,
          transientMessages,
        );
        transientHistoryThreadIdRef.current = threadIdRef.current;
        messagesRef.current = [];
      }

      const updates: Array<Partial<AgentThreadState> | null> = Object.values(
        data || {},
      );
      for (const update of updates) {
        if (update && "title" in update && update.title) {
          const currentThreadId = threadIdRef.current;
          if (currentThreadId) {
            setThreadTitleInCaches(queryClient, currentThreadId, update.title);
          }
        }
      }
    },
    onCustomEvent(event: unknown) {
      // Narrow `event.type` once; taskEventToSubtaskUpdate already validated the
      // task_* events, so the per-branch re-narrowing below reads this single
      // source of truth instead of re-checking the object shape each time.
      const eventType =
        typeof event === "object" && event !== null && "type" in event
          ? (event as { type: unknown }).type
          : undefined;

      if (eventType === "llm.stand_in" || eventType === "llm.withdrawn") {
        if (eventType === "llm.stand_in") alternate.current = true;
        const owner = viewOwner.current;
        setLiveMarks((prior) => ({
          owner,
          marks: updateMarks(
            prior?.owner === owner ? prior.marks : new Map(),
            event,
          ),
        }));
        return;
      }
      if (eventType === "client_reply_recovery") {
        const { run_id, kind } = event as { run_id?: unknown; kind?: unknown };
        if (
          typeof run_id === "string" &&
          (kind === "reconnecting" || kind === "interrupted") &&
          threadIdRef.current
        ) {
          if (kind === "interrupted") lastInterruptedRun.current = run_id;
          recordReplyIssue(threadIdRef.current, run_id, kind);
        }
        return;
      }

      if (eventType === "stream_replay_gap") {
        if (threadIdRef.current) clearTurnProgress(threadIdRef.current);
        setOptimisticMessages([]);
        setOptimisticThreadId(null);
        setLiveMessagesThreadId(null);
        setPendingSupersededRunIds(new Set());
        setPendingSupersededMessageIds(new Set());
        messagesRef.current = [];
        transientHistoryBridgeRef.current = [];
        transientHistoryOrderRef.current = [];
        transientHistoryThreadIdRef.current = null;
        summarizedRef.current = new Set<string>();
        localTurnOrderBaselineIdentitiesRef.current = null;
        tasksRef.current = {};
        setTasks({});
        // Delivery verdicts deliberately survive a gap. Everything else cleared
        // here is rebuilt from the durable state this recovery reloads; a
        // verdict is not stored anywhere the client can re-read, so dropping it
        // would restore the silence this frame exists to end.
        invalidateStoppedThreadCaches(queryClient, threadIdRef.current, isMock);
        toast.warning(t.conversation.streamReplayGap);
        return;
      }

      // The turn produced files and ended without presenting them. The graph
      // completed and the answer is checkpointed, so this is a correction, not
      // a stream failure: the worker publishes a control frame and lets the
      // stream reach ``end``, which keeps the SDK's ``onSuccess`` settle —
      // canonical history, the app's ``onFinish``, and the composer's view of
      // the turn that just finished. The notice anchored under that turn is the
      // whole signal; there is deliberately no toast, because the notice lands
      // where the reader already is and, unlike a toast, is still there
      // tomorrow.
      const deliveryFailure = parseArtifactDeliveryFailure(event);
      if (deliveryFailure) {
        recordDeliveryFailure(deliveryFailure);
        return;
      }

      // What the run is doing while the person waits, from admission on: the
      // activity row under the turn shows the latest stage in place of the
      // bare "Working…" until the first tool card or answer text takes over.
      const progress = parseTurnProgress(
        event,
        streamRunRef.current ?? readReconnectRun(threadIdRef.current) ?? null,
      );
      if (progress) {
        if (threadIdRef.current) {
          recordTurnProgress(threadIdRef.current, progress);
        }
        return;
      }

      // The sibling verdict: the files were presented, but the durable delivery
      // receipt could not be written. Nothing can be offered in place — the
      // files are already attached — and the archive path is unreliable until
      // someone re-reads durable state, so this one is a toast and it stays
      // red. The system's own bookkeeping is broken, which is a different fact
      // from "your file is one click away".
      if (parseArtifactDeliveryUnverified(event)) {
        toast.error(t.artifactDelivery.receiptToast);
        return;
      }

      const taskKey = (id: string) =>
        liveSubtaskKey(
          streamRunRef.current ?? readReconnectRun(threadIdRef.current),
          id,
        );
      const taskUpdate = taskEventToSubtaskUpdate(event);
      if (taskUpdate) {
        // Each dispatch reports its start before its steps, and a provider can
        // reuse a call id within the run. A replayed start brings its steps.
        if (eventType === "task_started")
          delete tasksRef.current[taskKey(taskUpdate.id)];
        updateSubtask({ ...taskUpdate, id: taskKey(taskUpdate.id) });
      }

      if (eventType === "task_running") {
        const e = event as {
          type: "task_running";
          task_id: string;
          message: AIMessage;
          message_index?: number;
        };
        // Accumulate the full step history instead of overwriting (#3779): keep
        // latestMessage for the collapsed-header tool-call hint, and append the
        // normalized step (assistant turn or tool output) to the timeline.
        updateSubtask({
          id: taskKey(e.task_id),
          latestMessage: e.message,
          steps: [messageToStep(e.message, e.message_index ?? 0)],
        });
        return;
      }

      if (eventType === "llm_retry") {
        // Localized notice, at most once per run; raw retry text from the
        // server stays hidden. A rejoined stream has no run id
        // until it ends, so it counts as one run.
        const run = streamRunRef.current ?? "rejoined";
        if (retryNoticeRunRef.current === run) return;
        retryNoticeRunRef.current = run;
        toast(t.chatModels.stillWorking);
      }
    },
    onError(error, meta) {
      streamRunRef.current = null;
      retryNoticeRunRef.current = null;
      const origin =
        submissionErrorOrigin(error) ??
        (meta ? admittedSubmissions.current.get(meta.run_id) : undefined);
      if (origin && (origin.retired || origin !== pendingSend.current)) return;
      if (
        meta &&
        currentViewThreadIdRef.current &&
        meta.thread_id !== currentViewThreadIdRef.current
      )
        return;
      // Nothing was admitted: the next run may be another page's.
      if (!meta) sentChoice.current = undefined;
      if (threadIdRef.current) clearTurnProgress(threadIdRef.current);
      setOptimisticMessages([]);
      setOptimisticThreadId(null);
      setLiveMessagesThreadId(null);
      const pendingReplay = pendingPreparedReplayRef.current;
      const replyRetryRefused = !meta && pendingReplay?.kind === "regenerate";
      pendingPreparedReplayRef.current = null;
      // The SDK resolves submit when it queues the stream. A refusal before
      // admission can arrive after that promise has already resolved.
      if (replyRetryRefused) pendingReplay.onAdmissionRefused?.();
      setPendingSupersededRunIds(new Set());
      setPendingSupersededMessageIds(new Set());
      const reporting = origin ? pendingSend.current : null;
      if (
        !recordAgentRefusal(error, "send", meta) &&
        !recordStorageRefusal(error, undefined, meta) &&
        !reporting?.reported &&
        (!reporting?.callerReportsAdmissionFailure || reporting.accepted)
      ) {
        if (reporting) reporting.reported = true;
        if (
          !reporting ||
          reporting.accepted ||
          !reportAdmissionFailure(error, reporting.threadId)
        ) {
          if (
            !conversationView ||
            lastInterruptedRun.current !== (meta?.run_id ?? recoveryRun?.runId)
          )
            toast.error(
              replyRetryRefused
                ? t.reply.againFailed
                : getStreamErrorToastMessage(error, t),
            );
        }
      }
      if (threadIdRef.current && !isMock) {
        void queryClient.invalidateQueries({
          queryKey: threadHistoryQueryKey(threadIdRef.current),
        });
        void queryClient.invalidateQueries({
          queryKey: threadTokenUsageQueryKey(threadIdRef.current),
        });
      }
    },
    onFinish(state, meta) {
      streamRunRef.current = null;
      retryNoticeRunRef.current = null;
      // A failed answer may mean a row stopped answering: read the marks again.
      if (alternate.current || endsInModelFailure(state.values.messages ?? []))
        void queryClient.invalidateQueries({ queryKey: MODELS_QUERY_KEY });
      alternate.current = false;
      const finishedRunId = meta?.run_id ?? recoveryRun?.runId;
      if (finishedRunId)
        setReplyIssues((current) => {
          if (current[finishedRunId]?.kind !== "reconnecting") return current;
          const next = { ...current };
          delete next[finishedRunId];
          return next;
        });
      if (meta)
        setRecoveryRun((run) => (run?.runId === meta.run_id ? null : run));
      if (meta) streamedRunIdsRef.current.add(meta.run_id);
      const origin = meta
        ? admittedSubmissions.current.get(meta.run_id)
        : undefined;
      if (origin && (origin.retired || origin !== pendingSend.current)) return;
      if (
        meta &&
        currentViewThreadIdRef.current &&
        meta.thread_id !== currentViewThreadIdRef.current
      )
        return;
      if (threadIdRef.current) clearTurnProgress(threadIdRef.current);
      if (
        firstReplyAccount &&
        !stoppingThreadIdRef.current &&
        hasFinalAgentAnswer(state.values.messages ?? [])
      ) {
        rememberFirstReply();
      }
      try {
        listeners.current.onFinish?.(state.values);
      } catch (error) {
        console.error("Thread onFinish listener failed:", error);
      }
      pendingPreparedReplayRef.current = null;
      invalidateStoppedThreadCaches(queryClient, threadIdRef.current, isMock);
    },
  });

  // Queue/Steer: the Gateway's recent inputs for this thread and the run that
  // can still take one. Keyed by account so a switch never shows or sends
  // another person's inputs.
  const runInputAccount = runInputOwner?.account ?? null;
  const runInputsActive = !isMock && runInputAccount !== null;
  const { isLoading: isThreadLoading, joinStream } = thread;
  // After a run ends, keep polling briefly so a queued input's run is found
  // even before it takes inputs; a stuck input does not poll forever.
  const lastRunInputBusyAtRef = useRef(0);
  const inputQuery = useQuery({
    queryKey: [...runInputsKey(onStreamThreadId ?? ""), runInputAccount],
    queryFn: ({ signal }) => fetchRunInputState(onStreamThreadId!, signal),
    enabled: runInputsActive && !!onStreamThreadId,
    refetchInterval: (query) =>
      isThreadLoading ||
      query.state.data?.active_run_id ||
      (query.state.data?.items.some((item) =>
        LIVE_RUN_INPUT_STATUSES.has(item.status),
      ) &&
        Date.now() - lastRunInputBusyAtRef.current < RUN_INPUT_SETTLE_POLL_MS)
        ? 1000
        : false,
    retry: false,
  });
  // Only answers fetched since this view started may name a run to follow:
  // a cached answer from an earlier visit can name a run that is long over.
  const runInputView = `${onStreamThreadId ?? ""}\u0000${runInputAccount ?? ""}`;
  // Read the query only while the feature is on: stream tests stub useQuery.
  const inputUpdatedAt = runInputsActive ? inputQuery.dataUpdatedAt : 0;
  const runInputViewRef = useRef({
    key: runInputView,
    cachedAt: inputUpdatedAt,
    unsettledSeen: new Set<string>(),
  });
  if (runInputViewRef.current.key !== runInputView)
    runInputViewRef.current = {
      key: runInputView,
      cachedAt: inputUpdatedAt,
      unsettledSeen: new Set<string>(),
    };
  const freshInputState =
    runInputsActive && inputUpdatedAt > runInputViewRef.current.cachedAt
      ? inputQuery.data
      : undefined;
  rememberUnsettledRunInputs(
    freshInputState,
    runInputViewRef.current.unsettledSeen,
  );
  const inputActiveRunId = runInputsActive
    ? (inputQuery.data?.active_run_id ?? null)
    : null;
  const activeRunInputModes = runInputsActive
    ? inputQuery.data?.active_run_modes
    : undefined;
  // The tab's own stream (submitted or rejoined after reload) is the run its
  // reconnect pointer names; it never counts as a run to follow.
  const reconnectRunId = readReconnectRun(onStreamThreadId);
  if (isThreadLoading && reconnectRunId)
    streamedRunIdsRef.current.add(reconnectRunId);
  // A newly admitted batch followup can exist before its input queue opens.
  // Its receipt invalidates this ordinary Run observer; cached old visits
  // must not be mistaken for a current admission.
  const recovering =
    !!recoveryRun &&
    recoveryRun.owner === viewOwner.current &&
    recoveryRun.threadId === onStreamThreadId &&
    !isThreadLoading;
  const runsQuery = useThreadRuns(onStreamThreadId ?? undefined, {
    enabled: !isMock && !!onStreamThreadId,
    refetchInterval: recovering ? 2000 : false,
  });
  const runView = `${onStreamThreadId ?? ""}\u0000${runInputAccount ?? ""}`;
  const runViewRef = useRef({
    key: runView,
    cachedAt: runsQuery.dataUpdatedAt,
  });
  if (runViewRef.current.key !== runView) {
    runViewRef.current = { key: runView, cachedAt: runsQuery.dataUpdatedAt };
  }
  const observedActiveRun =
    !isMock &&
    runsQuery.dataUpdatedAt > runViewRef.current.cachedAt &&
    Array.isArray(runsQuery.data)
      ? runsQuery.data.find((run) =>
          ["pending", "running"].includes(run.status),
        )
      : undefined;
  useEffect(() => {
    if (
      !recovering ||
      !recoveryRun ||
      !recoveryRun.owner.active ||
      recoveryRun.owner !== viewOwner.current
    )
      return;
    const latest = runsQuery.data?.find(
      (run) => run.run_id === recoveryRun.runId,
    );
    if (!latest || latest.status === "pending" || latest.status === "running")
      return;
    setRecoveryRun(null);
    invalidateStoppedThreadCaches(queryClient, recoveryRun.threadId);
  }, [recovering, recoveryRun, runsQuery.data, queryClient]);
  const inputFollowRunId = selectRunToFollow({
    state: freshInputState,
    unsettledSeen: runInputViewRef.current.unsettledSeen,
    streamed: streamedRunIdsRef.current,
    pointer: reconnectRunId,
  });
  const followRunId =
    inputFollowRunId ??
    (observedActiveRun &&
    observedActiveRun.run_id !== reconnectRunId &&
    !streamedRunIdsRef.current.has(observedActiveRun.run_id)
      ? observedActiveRun.run_id
      : null);
  const runInputBusy =
    isThreadLoading || inputActiveRunId !== null || followRunId !== null;
  const timedRunId =
    followRunId ??
    (isThreadLoading ? reconnectRunId : null) ??
    freshInputState?.active_run_id ??
    null;
  const timedRun =
    timedRunId && Array.isArray(runsQuery.data)
      ? runsQuery.data.find((run) => run.run_id === timedRunId)
      : undefined;
  const activeRunStartedAt =
    timedRun && ["pending", "running"].includes(timedRun.status)
      ? parseRunStartTime(timedRun.created_at)
      : null;
  useEffect(() => {
    if (runInputBusy) lastRunInputBusyAtRef.current = Date.now();
  }, [runInputBusy]);
  useEffect(() => {
    lastRunInputBusyAtRef.current = Date.now();
  }, [runInputView]);
  // An uncertain submission keeps its original request ID, files and settings.
  // Files with the same name can have different contents.
  const runInputAttemptRef = useRef<{
    threadId: string;
    runId: string;
    text: string;
    mode: RunInputMode;
    files: readonly File[];
    id: string;
    context?: Record<string, unknown>;
  } | null>(null);
  const runInputAbortRef = useRef<AbortController | null>(null);
  const [sendingRunInput, setSendingRunInput] = useState<{
    view: string;
    signal: AbortSignal;
  } | null>(null);
  useEffect(
    () => () => {
      runInputAbortRef.current?.abort();
      runInputAttemptRef.current = null;
    },
    [onStreamThreadId, runInputAccount],
  );
  const sendInput = useCallback(
    async (
      text: string,
      mode: RunInputMode,
      modelContext?: SendMessageOptions["modelContext"],
      files: readonly File[] = [],
    ) => {
      const targetThread = onStreamThreadId;
      const runId = inputActiveRunId;
      if (
        !targetThread ||
        !runId ||
        activeRunInputModes?.includes(mode) === false
      )
        throw new Error(t.inputBox.runInputUnavailable);
      const previous = runInputAttemptRef.current;
      const attempt =
        previous?.threadId === targetThread &&
        previous.text === text &&
        previous.mode === mode &&
        previous.files.length === files.length &&
        previous.files.every((file, index) => file === files[index])
          ? previous
          : {
              threadId: targetThread,
              runId,
              text,
              mode,
              files: [...files],
              id: crypto.randomUUID(),
              // A queued input starts its own run, so it carries the
              // composer's resolved settings, as an ordinary send does; a
              // steer joins the current run's.
              context:
                mode === "queue"
                  ? {
                      ...context,
                      ...modelContext,
                      ...runFlagsForContext(
                        context,
                        modelContext?.mode ?? context.mode,
                        getThreadEffortOverride(targetThread),
                      ),
                      thread_id: targetThread,
                    }
                  : undefined,
            };
      runInputAttemptRef.current = attempt;
      const controller = new AbortController();
      runInputAbortRef.current?.abort();
      runInputAbortRef.current = controller;
      setSendingRunInput({ view: runInputView, signal: controller.signal });
      const confirm = (item: RunInput) => {
        runInputAttemptRef.current = null;
        void queryClient.invalidateQueries({
          queryKey: runInputsKey(targetThread),
        });
        if (
          attempt.files.length &&
          item.status !== "cancelled" &&
          item.status !== "not_applied"
        )
          toast.success(t.inputBox.runInputFilesQueued);
        return item;
      };
      try {
        const item = await submitRunInput({
          threadId: targetThread,
          runId: attempt.runId,
          requestId: attempt.id,
          text: attempt.text,
          mode: attempt.mode,
          context: attempt.context,
          files: attempt.files,
          signal: controller.signal,
        });
        if (controller.signal.aborted)
          throw new DOMException("The input was retired", "AbortError");
        return confirm(item);
      } catch (error) {
        if (!controller.signal.aborted) {
          // The reply may have been lost after the Gateway stored the input.
          const accepted = await fetchRunInputState(
            targetThread,
            controller.signal,
          )
            .then(({ items }) =>
              items.find(
                (item) =>
                  item.id === attempt.id &&
                  item.target_run_id === attempt.runId,
              ),
            )
            .catch(() => undefined);
          if (controller.signal.aborted)
            throw new DOMException("The input was retired", "AbortError");
          if (accepted) return confirm(accepted);
          // Only a conflict rejects the attempt: let the next one target the
          // current run. Any other failure keeps its run, ID and context,
          // because the recent-input list can omit an accepted input.
          if (
            !controller.signal.aborted &&
            runInputAttemptRef.current === attempt &&
            error instanceof RunInputRequestError &&
            error.status === 409
          )
            runInputAttemptRef.current = null;
          toast.error(
            attempt.files.length && error instanceof RunInputRequestError
              ? error.status === 413
                ? t.inputBox.runInputFilesTooLarge
                : error.status === 507
                  ? t.inputBox.runInputFilesFull
                  : t.inputBox.runInputUnavailable
              : t.inputBox.runInputUnavailable,
          );
        }
        throw error;
      } finally {
        if (runInputAbortRef.current === controller) {
          runInputAbortRef.current = null;
          if (!controller.signal.aborted) setSendingRunInput(null);
        }
      }
    },
    [
      activeRunInputModes,
      context,
      inputActiveRunId,
      onStreamThreadId,
      queryClient,
      runInputView,
      // Read the message only when sending: stream tests mock a partial `t`.
      t,
    ],
  );
  // Follow a run this view is not streaming: one a queued or re-sent input
  // started, or one another tab started. Recording the tab's reconnect pointer
  // lets Stop cancel it and a reload rejoin it; the SDK clears it on settle.
  useEffect(() => {
    if (
      !followRunId ||
      !onStreamThreadId ||
      isThreadLoading ||
      stoppingThreadId !== null
    )
      return;
    streamedRunIdsRef.current.add(followRunId);
    rememberReconnectRun(onStreamThreadId, followRunId);
    setRecoveryRun({
      threadId: onStreamThreadId,
      runId: followRunId,
      owner: viewOwner.current,
    });
    // An exhausted SDK rejoin leaves the observer responsible for settlement.
    streamRunRef.current = followRunId;
    void joinStream(followRunId).catch(() => {
      if (streamRunRef.current === followRunId) streamRunRef.current = null;
    });
  }, [
    followRunId,
    isThreadLoading,
    joinStream,
    onStreamThreadId,
    stoppingThreadId,
  ]);

  const stopThread = useCallback(async () => {
    const stoppedThreadId =
      threadIdRef.current ?? displayThreadId ?? threadId ?? null;
    if (stoppingThreadIdRef.current) return;
    stoppingThreadIdRef.current = stoppedThreadId;
    setStoppingThreadId(stoppedThreadId);
    if (stoppedThreadId) clearTurnProgress(stoppedThreadId);
    const pendingReplay = pendingPreparedReplayRef.current;
    const stoppedSubmission = pendingSend.current;
    const stoppedOwner = viewOwner.current;
    // The tab's own run is cancelled through its reconnect pointer; a run
    // about to be followed has none yet, so cancel that one by name.
    const stoppedRunId = readReconnectRun(stoppedThreadId);
    const unfollowedRunId = followRunId;
    if (
      stoppedSubmission?.beforeReply &&
      stoppedSubmission.phase === "send" &&
      !stoppedSubmission.accepted &&
      !stoppedSubmission.runId &&
      !stoppedRunId &&
      !unfollowedRunId &&
      stoppedSubmission.threadId === currentViewThreadIdRef.current &&
      stoppedOwner.active
    ) {
      stoppedSubmission.retired = true;
      stoppedSubmission.failure = new ThreadSubmissionStoppedBeforeReply();
      stoppedSubmission.settleAdmission();
      setStoppedBeforeReply({
        owner: stoppedOwner,
        submission: stoppedSubmission.beforeReply,
      });
    }
    try {
      await stopThreadAndInvalidateCaches(
        queryClient,
        async () => {
          if (unfollowedRunId && stoppedThreadId && !isMock)
            await getAPIClient(isMock).runs.cancel(
              stoppedThreadId,
              unfollowedRunId,
              true,
            );
          await thread.stop();
        },
        stoppedThreadId,
        isMock,
      );
      const runId = stoppedRunId ?? unfollowedRunId ?? stoppedSubmission?.runId;
      if (runId && stoppedThreadId && stoppedOwner === viewOwner.current) {
        recordReplyIssue(stoppedThreadId, runId, "stopped");
      }
      // The input list can report a cancelled run for a moment longer.
      if (stoppedRunId) streamedRunIdsRef.current.add(stoppedRunId);
      if (unfollowedRunId) streamedRunIdsRef.current.add(unfollowedRunId);
      if (stoppedSubmission && !stoppedSubmission.retired) {
        stoppedSubmission.retired = true;
        stoppedSubmission.failure = new DOMException(
          "The submission was stopped",
          "AbortError",
        );
        stoppedSubmission.settleAdmission();
      }
      if (pendingReplay) {
        setOptimisticMessages([]);
        setOptimisticThreadId(null);
        clearPreparedReplayMasks(pendingReplay);
      }
    } catch (error) {
      if (!stoppedOwner.active || viewOwner.current !== stoppedOwner) return;
      if (!recordAgentRefusal(error, "stop"))
        toast.error(getStreamErrorToastMessage(error, t));
    } finally {
      stoppingThreadIdRef.current = null;
      setStoppingThreadId(null);
    }
  }, [
    clearPreparedReplayMasks,
    clearTurnProgress,
    recordAgentRefusal,
    recordReplyIssue,
    displayThreadId,
    followRunId,
    isMock,
    queryClient,
    t,
    thread,
    threadId,
  ]);

  const hasVisibleStreamState =
    Boolean(threadId) || liveMessagesThreadId === currentViewThreadId;
  const persistedMessages = useMemo(() => {
    if (!hasVisibleStreamState) {
      return EMPTY_MESSAGES;
    }
    const filtered = thread.messages.filter(
      (message) => !message.id || !pendingSupersededMessageIds.has(message.id),
    );
    // The SDK getter mints a fresh [] on every read while the stream has no
    // values; normalize to a stable identity so downstream effects keyed on
    // this array cannot re-fire (and setState-loop) on idle renders.
    return filtered.length === 0 ? EMPTY_MESSAGES : filtered;
  }, [hasVisibleStreamState, pendingSupersededMessageIds, thread.messages]);
  const visibleHistory = useMemo(
    () => (threadId ? history : []),
    [history, threadId],
  );
  const humanMessageCount = persistedMessages.filter(
    (m) => m.type === "human",
  ).length;
  const latestMessageCountsRef = useRef({ humanMessageCount });
  const sendInFlightRef = useRef(false);
  const messagesRef = useRef<Message[]>([]);
  // Non-null only after a turn submitted by this mounted client. Keep it after
  // finish/stop/error because the SDK can retain its transient event order in
  // the settled frame. The next local submit replaces it and a thread switch or
  // replay gap clears it. An empty set is meaningful for a new thread and must
  // not be confused with a reconnect that has no local turn anchor.
  const localTurnOrderBaselineIdentitiesRef = useRef<Set<string> | null>(null);
  // Current-stream lifecycle bridge for messages removed from the checkpoint
  // tail before the canonical run-event page refetch observes the journal
  // flush. It is never appended into useThreadHistory's persisted pages.
  const transientHistoryBridgeRef = useRef<Message[]>([]);
  // Full identity order of each captured checkpoint. Confirmed bridge entries
  // are pruned from the message buffer, but remain here as non-rendering
  // anchors so an older rescue can be placed before a newest-first page.
  const transientHistoryOrderRef = useRef<readonly string[]>([]);
  const transientHistoryThreadIdRef = useRef<string | null>(null);
  // The run-scoped committed display ledger supplies message objects when a
  // compaction replacement outruns React or several rolling checkpoint windows
  // pass between compactions. The merged order separately anchors those
  // objects against canonical history.
  const renderedMessageSnapshotRef = useRef<{
    threadId: string | null;
    lastVisibleHumanId?: string;
    messages: Message[];
    order: readonly string[];
  }>({
    threadId: null,
    messages: EMPTY_MESSAGES,
    order: EMPTY_MESSAGE_IDENTITIES,
  });
  const summarizedRef = useRef<Set<string>>(null);
  // Track human message count before sending to prevent clearing optimistic
  // messages before the server's human message arrives (e.g. when AI messages
  // from "messages-tuple" events arrive before the input human message from
  // "values" events).
  const prevHumanMsgCountRef = useRef(humanMessageCount);

  latestMessageCountsRef.current = { humanMessageCount };
  summarizedRef.current ??= new Set<string>();

  // Reset thread-local pending UI state when switching between threads so
  // optimistic messages and in-flight guards do not leak across chat views.
  useEffect(() => {
    startedRef.current = false;
    if (!pendingSend.current || pendingSend.current.accepted)
      sendInFlightRef.current = false;
    messagesRef.current = [];
    transientHistoryBridgeRef.current = [];
    transientHistoryOrderRef.current = [];
    transientHistoryThreadIdRef.current = null;
    renderedMessageSnapshotRef.current = {
      threadId: null,
      messages: EMPTY_MESSAGES,
      order: EMPTY_MESSAGE_IDENTITIES,
    };
    summarizedRef.current = new Set<string>();
    localTurnOrderBaselineIdentitiesRef.current = null;
    pendingPreparedReplayRef.current = null;
    setPendingSupersededRunIds(new Set());
    setPendingSupersededMessageIds(new Set());
    prevHumanMsgCountRef.current =
      latestMessageCountsRef.current.humanMessageCount;
    // Delivery verdicts deliberately survive a thread switch. They are keyed by
    // run, so they cannot render under the wrong turn, and clearing them would
    // drop the notice on the most ordinary navigation there is — glancing at
    // another chat and coming back.
  }, [threadId]);

  // Release entries individually once canonical history confirms their stable
  // identities. Keep unconfirmed entries across failure/refetch within this
  // page lifecycle so a temporary persistence gap cannot hide a turn.
  useEffect(() => {
    transientHistoryBridgeRef.current = pruneConfirmedTransientMessages(
      transientHistoryBridgeRef.current,
      visibleHistory,
    );
    if (transientHistoryBridgeRef.current.length === 0) {
      transientHistoryOrderRef.current = [];
      transientHistoryThreadIdRef.current = null;
    }
  }, [visibleHistory]);

  useEffect(() => {
    if (optimisticThreadId && optimisticThreadId !== currentViewThreadId) {
      setOptimisticMessages([]);
      setOptimisticThreadId(null);
    }
    if (liveMessagesThreadId && liveMessagesThreadId !== currentViewThreadId) {
      setLiveMessagesThreadId(null);
    }
  }, [currentViewThreadId, liveMessagesThreadId, optimisticThreadId]);

  // Clear optimistic when server messages arrive.
  // For messages with a human optimistic message, wait until the server's
  // human message has arrived to avoid clearing before canonical history (or
  // replay-gap recovery) reports the input after individual messages-tuple
  // events for AI messages.
  const optimisticMessageCount = optimisticMessages.length;
  const hasHumanOptimistic = optimisticMessages.some((m) => m.type === "human");
  useEffect(() => {
    if (optimisticMessageCount === 0) return;

    const newHumanMsgArrived = humanMessageCount > prevHumanMsgCountRef.current;

    if (!hasHumanOptimistic || newHumanMsgArrived) {
      setOptimisticMessages([]);
      setOptimisticThreadId(null);
    }
  }, [hasHumanOptimistic, humanMessageCount, optimisticMessageCount]);

  useEffect(() => {
    if (
      optimisticMessageCount > 0 &&
      areOptimisticMessagesConfirmed(optimisticMessages, persistedMessages)
    ) {
      setOptimisticMessages([]);
      setOptimisticThreadId(null);
    }
  }, [optimisticMessageCount, optimisticMessages, persistedMessages]);

  const sendMessage = useCallback(
    async (
      threadId: string,
      message: PromptInputMessage,
      extraContext?: Record<string, unknown>,
      options?: SendMessageOptions,
    ) => {
      if (sendInFlightRef.current || stoppingThreadIdRef.current !== null) {
        throw new ThreadSendNotAdmittedError();
      }
      sendInFlightRef.current = true;
      let settleAdmission!: () => void;
      const admission = new Promise<void>((resolve) => {
        settleAdmission = resolve;
      });
      const pending = {
        sequence: ++refusalSequence.current,
        threadId,
        phase: "send" as "upload" | "send",
        message: { ...message, files: [...message.files] } as
          | PromptInputMessage
          | undefined,
        newThread: !startedRef.current && !onStreamThreadId,
        accepted: false,
        reported: false,
        callerReportsAdmissionFailure:
          options?.callerReportsAdmissionFailure === true,
        beforeReply: undefined as PendingReplySubmission | undefined,
        networkRequestId: networkRequestId(options?.additionalKwargs),
        agentSource:
          agentBound.current && options?.additionalKwargs?.hide_from_ui !== true
            ? {
                text: message.text,
                files: savedAgentAttachments(options?.additionalKwargs?.files),
                baseline: new Set(
                  messagesRef.current.map(
                    (message) => messageIdentity(message) ?? message,
                  ),
                ),
              }
            : undefined,
        failure: undefined as unknown,
        admission,
        settleAdmission,
        runId: undefined as string | undefined,
        retired: false,
      };
      if (pendingSend.current) pendingSend.current.agentSource = undefined;
      pendingSend.current = pending;
      setStoppedBeforeReply(null);
      setRunRefusal(null);
      setAgentRunRefusal(null);
      takeRefusal(threadId);

      // The send has genuinely proceeded past the in-flight guard, so callers
      // can now run one-time cleanup that must not fire on the dropped path.

      const text = message.text.trim();

      // Capture the current human message count before showing optimistic
      // messages so we can wait for the server's copy of the user input.
      prevHumanMsgCountRef.current = humanMessageCount;
      localTurnOrderBaselineIdentitiesRef.current = new Set(
        persistedMessages
          .map(messageIdentity)
          .filter((id): id is string => Boolean(id)),
      );

      // Build optimistic files list with uploading status
      const optimisticFiles: FileInMessage[] = (message.files ?? []).map(
        (f) => ({
          filename: f.filename ?? "",
          size: 0,
          status: "uploading" as const,
        }),
      );

      const hideFromUI = options?.additionalKwargs?.hide_from_ui === true;
      const savedFiles = options?.savedFiles ?? [];
      const optimisticAdditionalKwargs = {
        ...options?.additionalKwargs,
        ...(savedFiles.length || optimisticFiles.length
          ? { files: [...savedFiles, ...optimisticFiles] }
          : {}),
      };

      const sendOwner = viewOwner.current;
      const snapshot = renderedMessageSnapshotRef.current;
      const previousHumanId = pending.newThread
        ? null
        : snapshot.threadId === threadId
          ? snapshot.lastVisibleHumanId
          : undefined;
      const newOptimistic: Message[] = [];
      if (!hideFromUI) {
        newOptimistic.push({
          type: "human",
          id: `opt-human-${Date.now()}-${pending.sequence}`,
          content: text ? [{ type: "text", text }] : "",
          additional_kwargs: optimisticAdditionalKwargs,
        });
      }

      const optimisticId = newOptimistic[0]?.id;
      if (conversationView && optimisticId) {
        pending.beforeReply = {
          messageId: optimisticId,
          threadId,
          message,
          context: extraContext,
          options,
        };
      }
      const sentTurn =
        options?.keepSentMessageInView && optimisticId
          ? { optimisticId, previousHumanId, text }
          : null;
      if (sentTurn) setComposerTurn({ owner: sendOwner, turn: sentTurn });

      if (optimisticFiles.length > 0 && !hideFromUI) {
        // Mock AI message while files are being uploaded
        newOptimistic.push({
          type: "ai",
          id: `${UPLOAD_PLACEHOLDER_ID_PREFIX}${Date.now()}`,
          content: t.uploads.uploadingFiles,
          additional_kwargs: { element: UPLOAD_PLACEHOLDER_ELEMENT },
        });
      }
      setOptimisticThreadId(threadId);
      setLiveMessagesThreadId(threadId);
      setOptimisticMessages(newOptimistic);
      if (conversationView && optimisticId) options?.onVisible?.();

      listeners.current.onSend?.(threadId);

      let uploadedFileInfo: UploadedFileInfo[] = [];

      try {
        // Upload files first if any
        if (message.files && message.files.length > 0) {
          pending.phase = "upload";
          setIsUploading(true);
          try {
            const filePromises = message.files.map((fileUIPart) =>
              promptInputFilePartToFile(fileUIPart),
            );

            const conversionResults = await Promise.all(filePromises);
            const files = conversionResults.filter(
              (file): file is File => file !== null,
            );
            const failedConversions = conversionResults.length - files.length;

            if (failedConversions > 0) {
              throw new Error(
                `Failed to prepare ${failedConversions} attachment(s) for upload. Please retry.`,
              );
            }

            if (!threadId) {
              throw new Error("Thread is not ready for file upload.");
            }

            if (files.length > 0) {
              const uploadResponse = await uploadFiles(threadId, files);
              uploadedFileInfo = uploadResponse.files;
              if ((uploadResponse.skipped_files ?? []).length > 0) {
                // Some attachments were refused (an unsafe name, for
                // example); the message goes out with the ones stored.
                toast.warning(uploadResponse.message);
              }

              // The upload is done: the human message carries the files and
              // the placeholder leaves, so the activity row can say what the
              // run is doing from here on.
              const uploadedFiles: FileInMessage[] = uploadedFileInfo.map(
                (info) => ({
                  filename: info.filename,
                  size: info.size,
                  path: info.virtual_path,
                  status: "uploaded" as const,
                }),
              );
              setOptimisticMessages((messages) =>
                optimisticMessagesAfterUpload(messages, [
                  ...savedFiles,
                  ...uploadedFiles,
                ]),
              );
            }
          } catch (error) {
            const errorMessage =
              error instanceof Error
                ? error.message
                : "Failed to upload files.";
            if (!recordStorageRefusal(error, "upload", undefined, pending))
              toast.error(errorMessage);
            setOptimisticMessages([]);
            setOptimisticThreadId(null);
            setLiveMessagesThreadId(null);
            throw error;
          } finally {
            setIsUploading(false);
          }
        }

        // Build files metadata for submission (included in additional_kwargs)
        pending.phase = "send";
        const filesForSubmit: FileInMessage[] = uploadedFileInfo.map(
          (info) => ({
            filename: info.filename,
            size: info.size,
            path: info.virtual_path,
            status: "uploaded" as const,
          }),
        );

        const input = {
          messages: buildThreadSubmitMessages({
            text,
            additionalKwargs: options?.additionalKwargs,
            additionalInputMessages: options?.additionalInputMessages,
            savedFiles,
            filesForSubmit,
          }),
        };
        const metadata = {};
        sentChoice.current =
          context.model_choice as ChoiceContext["model_choice"];
        observeSubmission(input, metadata, {
          origin: pending,
          created(meta) {
            admittedSubmissions.current.set(meta.run_id, pending);
            if (admittedSubmissions.current.size > 64)
              admittedSubmissions.current.delete(
                admittedSubmissions.current.keys().next().value!,
              );
            if (pending.retired) return;
            if (meta.thread_id !== pending.threadId) {
              pending.failure = new Error(
                "Run admission did not match the submitted conversation.",
              );
            } else {
              pending.accepted = true;
              pending.runId = meta.run_id;
              if (
                sentTurn &&
                sendOwner.active &&
                sendOwner === viewOwner.current
              ) {
                setComposerTurn({
                  owner: sendOwner,
                  turn: { ...sentTurn, runId: meta.run_id },
                });
              }
              // Admission owns these bytes now. A later run error must not
              // restore an accepted draft or retain its browser File objects.
              pending.message = undefined;
            }
            pending.settleAdmission();
          },
          failed(error) {
            if (pending.retired) return;
            pending.failure = error;
            pending.settleAdmission();
          },
        });
        await thread.submit(input, {
          threadId: threadId,
          metadata,
          // No streamSubgraphs: subtask progress arrives via root-namespace
          // custom events, while subgraph frames would leak a delegated
          // subagent's values/messages into the thread view (#4399).
          streamResumable: true,
          config: {
            recursion_limit: 1000,
          },
          context: {
            ...extraContext,
            ...context,
            ...(options?.conversationReferences?.length
              ? { conversation_references: options.conversationReferences }
              : {}),
            ...options?.modelContext,
            ...runFlagsForContext(
              context,
              options?.modelContext?.mode ?? context.mode,
              getThreadEffortOverride(threadId),
              extraContext,
            ),
            reply_in_interface: replyInInterface || undefined,
            thread_id: threadId,
          },
        });
        // submit can resolve before its HTTP callback. Admission, rather than
        // stream completion, owns the draft/attachments and the send guard.
        await pending.admission;
        // The SDK reports failures through onError and still resolves submit.
        // Reject this request so the composer retains its submitted attachments.
        if (pending.failure !== undefined)
          throw pending.failure instanceof Error
            ? pending.failure
            : Object.assign(new Error("File operation refused"), {
                refusal: readStorageRefusal(pending.failure),
              });
        if (pending.retired || !pending.accepted)
          throw new ThreadSendNotAdmittedError();
        options?.onSent?.();
        void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
        void queryClient.invalidateQueries({
          queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
        });
      } catch (error) {
        const handled =
          recordAgentRefusal(error, "send", undefined, pending) ||
          recordStorageRefusal(error, pending.phase, undefined, pending);
        if (pending.retired || pendingSend.current !== pending) throw error;
        sentChoice.current = undefined;
        // Admission may reject before the SDK's later onError callback. Report
        // from this still-owned attempt before finally retires its pointer.
        if (
          !handled &&
          pending.phase === "send" &&
          !pending.reported &&
          (!pending.callerReportsAdmissionFailure || pending.accepted) &&
          pending.threadId === currentViewThreadIdRef.current
        ) {
          pending.reported = true;
          const failure = pending.failure ?? error;
          if (
            pending.accepted ||
            !reportAdmissionFailure(failure, pending.threadId)
          ) {
            toast.error(getStreamErrorToastMessage(failure, t));
          }
        }
        setOptimisticMessages([]);
        setOptimisticThreadId(null);
        setLiveMessagesThreadId(null);
        setIsUploading(false);
        localTurnOrderBaselineIdentitiesRef.current = null;
        throw error;
      } finally {
        pending.settleAdmission();
        // Retain admitted run identity until the next send. An older run's
        // callbacks cannot refuse or settle that later admission.
        if (pendingSend.current === pending) {
          if (!pending.accepted || pending.retired) {
            pendingSend.current = null;
            if (sentTurn)
              setComposerTurn((current) =>
                current?.turn === sentTurn ? null : current,
              );
          }
          sendInFlightRef.current = false;
        }
      }
    },
    [
      thread,
      t,
      context,
      replyInInterface,
      queryClient,
      humanMessageCount,
      persistedMessages,
      recordStorageRefusal,
      recordAgentRefusal,
      reportAdmissionFailure,
      onStreamThreadId,
      conversationView,
    ],
  );

  const submitPreparedReplay = useCallback(
    async <TPrepared extends RegeneratePrepareResponse>({
      threadId,
      prepare,
      getSupersededMessageIds,
      getOptimisticMessages,
      onAdmissionRefused,
    }: {
      threadId: string;
      prepare: () => Promise<TPrepared>;
      getSupersededMessageIds: (prepared: TPrepared) => string[];
      getOptimisticMessages?: (prepared: TPrepared) => Message[];
      onAdmissionRefused?: () => void;
    }) => {
      if (
        sendInFlightRef.current ||
        stoppingThreadIdRef.current !== null ||
        !threadId
      ) {
        return false;
      }
      sendInFlightRef.current = true;
      prevHumanMsgCountRef.current = humanMessageCount;
      pendingSend.current = null;
      localTurnOrderBaselineIdentitiesRef.current = new Set(
        persistedMessages
          .map(messageIdentity)
          .filter((id): id is string => Boolean(id)),
      );
      setLiveMessagesThreadId(threadId);
      listeners.current.onSend?.(threadId);
      let preparedSupersededRunId: string | null = null;
      let preparedSupersededMessageIds: string[] = [];

      try {
        const prepared = await prepare();
        preparedSupersededRunId = prepared.target_run_id;
        preparedSupersededMessageIds = getSupersededMessageIds(prepared);
        prevHumanMsgCountRef.current = countHumanMessagesExcludingSuperseded(
          persistedMessages,
          preparedSupersededMessageIds,
        );
        const replacementHumanMessageId =
          "replacement_human_message_id" in prepared &&
          typeof prepared.replacement_human_message_id === "string"
            ? prepared.replacement_human_message_id
            : undefined;
        const pendingReplay: PendingPreparedReplayMask = {
          kind: replacementHumanMessageId ? "edit" : "regenerate",
          targetRunId: prepared.target_run_id,
          supersededMessageIds: preparedSupersededMessageIds,
          replacementHumanMessageId,
          onAdmissionRefused,
        };
        pendingPreparedReplayRef.current = pendingReplay;
        setPendingSupersededRunIds((current) => {
          const next = new Set(current);
          next.add(prepared.target_run_id);
          return next;
        });
        setPendingSupersededMessageIds((current) => {
          const next = new Set(current);
          for (const id of preparedSupersededMessageIds) {
            next.add(id);
          }
          return next;
        });

        const nextOptimisticMessages = getOptimisticMessages?.(prepared) ?? [];
        if (nextOptimisticMessages.length > 0) {
          setOptimisticThreadId(threadId);
          setOptimisticMessages(nextOptimisticMessages);
        }

        // Saved context can contain references from an earlier send.
        // Replay only the input granted by the preparation response.
        const replayContext = { ...context };
        sentChoice.current =
          context.model_choice as ChoiceContext["model_choice"];
        delete replayContext.conversation_references;
        await thread.submit(prepared.input, {
          threadId,
          checkpoint: prepared.checkpoint,
          metadata: prepared.metadata,
          // No streamSubgraphs — same contract as the main submit path (#4399).
          streamResumable: true,
          config: {
            recursion_limit: 1000,
          },
          context: {
            ...replayContext,
            ...runFlagsForContext(
              context,
              context.mode,
              getThreadEffortOverride(threadId),
            ),
            reply_in_interface: replyInInterface || undefined,
            thread_id: threadId,
          },
        });
        void queryClient.invalidateQueries({ queryKey: ["thread", threadId] });
        void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
        void queryClient.invalidateQueries({
          queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
        });
        void queryClient.invalidateQueries({
          queryKey: threadHistoryQueryKey(threadId),
        });
        void queryClient.invalidateQueries({
          queryKey: threadTokenUsageQueryKey(threadId),
        });
        return true;
      } catch (error) {
        sentChoice.current = undefined;
        setOptimisticMessages([]);
        setOptimisticThreadId(null);
        setLiveMessagesThreadId(null);
        localTurnOrderBaselineIdentitiesRef.current = null;
        if (preparedSupersededRunId) {
          const supersededRunId = preparedSupersededRunId;
          pendingPreparedReplayRef.current = null;
          setPendingSupersededRunIds((current) =>
            removeSetItems(current, [supersededRunId]),
          );
          setPendingSupersededMessageIds((current) =>
            removeSetItems(current, preparedSupersededMessageIds),
          );
        }
        toast.error(getStreamErrorToastMessage(error, t));
        return false;
      } finally {
        sendInFlightRef.current = false;
      }
    },
    [
      context,
      replyInInterface,
      humanMessageCount,
      persistedMessages,
      queryClient,
      t,
      thread,
    ],
  );

  const regenerateMessage = useCallback(
    async (
      threadId: string,
      messageId: string,
      supersededMessageIds: string[] = [messageId],
      onAdmissionRefused?: () => void,
    ) => {
      if (!messageId) {
        return false;
      }
      return submitPreparedReplay({
        threadId,
        onAdmissionRefused,
        prepare: async () => {
          const response = await fetch(
            `${getBackendBaseURL()}/api/threads/${encodeURIComponent(
              threadId,
            )}/runs/regenerate/prepare`,
            {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
              },
              credentials: "include",
              body: JSON.stringify({ message_id: messageId }),
            },
          );
          if (!response.ok) {
            throw await preparedReplayError(response, t, t.reply.againFailed);
          }
          return (await response.json()) as RegeneratePrepareResponse;
        },
        getSupersededMessageIds: () => supersededMessageIds,
      });
    },
    [submitPreparedReplay, t],
  );

  const editAndRegenerateMessage = useCallback(
    async (
      threadId: string,
      humanMessageId: string,
      replacementText: string,
    ) => {
      if (!humanMessageId) {
        return false;
      }
      return submitPreparedReplay<EditRegeneratePrepareResponse>({
        threadId,
        prepare: async () => {
          const response = await fetch(
            `${getBackendBaseURL()}/api/threads/${encodeURIComponent(
              threadId,
            )}/runs/edit-regenerate/prepare`,
            {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
              },
              credentials: "include",
              body: JSON.stringify({
                human_message_id: humanMessageId,
                replacement_text: replacementText,
              }),
            },
          );
          if (!response.ok) {
            throw await preparedReplayError(response, t);
          }
          return (await response.json()) as EditRegeneratePrepareResponse;
        },
        getSupersededMessageIds: (prepared) => prepared.source_message_ids,
        getOptimisticMessages: (prepared) => prepared.input.messages ?? [],
      });
    },
    [submitPreparedReplay, t],
  );

  // Cache the latest thread messages in a ref to compare against incoming history messages for deduplication,
  // and to allow access to the full message list in onUpdateEvent without causing re-renders.
  if (persistedMessages.length >= messagesRef.current.length) {
    messagesRef.current = persistedMessages;
  }

  // Render-facing coalesced snapshot. Refs, counters and usage tracking keep
  // consuming the per-chunk array above so lifecycle semantics (optimistic
  // clearing, summarization capture, token-usage baselines) are unchanged.
  const renderMessages = useCoalescedStreamMessages(
    persistedMessages,
    thread.isLoading,
  );

  const rawVisibleOptimisticMessages = getVisibleOptimisticMessages(
    optimisticThreadId === currentViewThreadId ? optimisticMessages : [],
    prevHumanMsgCountRef.current,
    humanMessageCount,
  );
  const visibleOptimisticMessages =
    rawVisibleOptimisticMessages.length === 0
      ? EMPTY_MESSAGES
      : rawVisibleOptimisticMessages;

  const transientHistoryOrder =
    transientHistoryBridgeRef.current.length > 0 &&
    transientHistoryThreadIdRef.current === threadId
      ? mergeTransientHistoryBridgeOrder(
          transientHistoryOrderRef.current,
          persistedMessages,
        )
      : transientHistoryOrderRef.current;
  const previouslyRenderedOrder =
    renderedMessageSnapshotRef.current.threadId === threadId
      ? renderedMessageSnapshotRef.current.order
      : EMPTY_MESSAGE_IDENTITIES;

  // Commit the extended non-rendering order skeleton after React commits this
  // render. The local value above keeps this render correctly anchored without
  // mutating a ref during render.
  useEffect(() => {
    if (
      transientHistoryBridgeRef.current.length > 0 &&
      transientHistoryThreadIdRef.current === threadId
    ) {
      transientHistoryOrderRef.current = mergeTransientHistoryBridgeOrder(
        transientHistoryOrderRef.current,
        persistedMessages,
      );
    }
  }, [persistedMessages, threadId]);

  // The transient-bridge refs mutate in lockstep with stream/history updates
  // already captured by these deps, and resolveTransientHistoryBridge is
  // idempotent for entries canonical history has absorbed, so memoizing on the
  // coalesced snapshot cannot pin a stale bridge.
  const sentTurn =
    composerTurn?.owner === viewOwner.current ? composerTurn.turn : null;
  const mergedMessages = useMemo(() => {
    const effectiveHistory = resolveThreadTransientHistoryBridge(
      visibleHistory,
      transientHistoryBridgeRef.current,
      transientHistoryThreadIdRef.current,
      threadId,
      transientHistoryOrder,
      previouslyRenderedOrder,
    );
    const merged = applyMarks(
      mergeMessages(
        effectiveHistory,
        renderMessages,
        visibleOptimisticMessages,
        sentTurn,
      ),
      responseMarks,
    );
    const localTurnOrderBaseline = localTurnOrderBaselineIdentitiesRef.current;
    return localTurnOrderBaseline === null
      ? restoreReconnectedTurnMessageOrder(merged)
      : restoreLocalTurnMessageOrder(merged, localTurnOrderBaseline);
  }, [
    responseMarks,
    previouslyRenderedOrder,
    renderMessages,
    sentTurn,
    threadId,
    transientHistoryOrder,
    visibleHistory,
    visibleOptimisticMessages,
  ]);
  useEffect(() => {
    const visibleMergedMessages = mergedMessages.filter(
      (message) =>
        !isHiddenFromUIMessage(message) && !message.id?.startsWith("opt-"),
    );
    const previousLedger =
      thread.isLoading &&
      renderedMessageSnapshotRef.current.threadId === threadId
        ? renderedMessageSnapshotRef.current.messages
        : EMPTY_MESSAGES;
    const renderedMessageLedger = mergeRenderedMessageLedger(
      previousLedger,
      visibleMergedMessages,
      pendingSupersededMessageIds,
    );
    // A visible human may have no ID and therefore may be absent from the
    // identity ledger. Never mistake its predecessor for the send boundary.
    let lastVisibleHumanId: string | undefined;
    for (let index = mergedMessages.length - 1; index >= 0; index--) {
      const message = mergedMessages[index];
      if (
        message?.type === "human" &&
        !isHiddenFromUIMessage(message) &&
        !isLocalOptimistic(message, visibleOptimisticMessages)
      ) {
        lastVisibleHumanId = message.id;
        break;
      }
    }
    renderedMessageSnapshotRef.current = {
      threadId: threadId ?? null,
      lastVisibleHumanId,
      messages: renderedMessageLedger,
      order: renderedMessageLedger
        .map(messageIdentity)
        .filter(isNonEmptyString),
    };
  }, [
    mergedMessages,
    pendingSupersededMessageIds,
    thread.isLoading,
    threadId,
    visibleOptimisticMessages,
  ]);

  // Merge history, live stream, and optimistic messages for display
  // History messages may overlap with thread.messages; thread.messages take precedence
  const mergedThread = {
    ...thread,
    stop: stopThread,
    isLoading:
      thread.isLoading ||
      followRunId !== null ||
      (stoppingThreadId !== null && stoppingThreadId === currentViewThreadId),
    values: hasVisibleStreamState ? thread.values : EMPTY_THREAD_VALUES,
    messages: mergedMessages,
  } as typeof thread;

  const pendingResend = useRef<typeof viewOwner.current | null>(null);
  const latestSend = useRef({ sendMessage, mergedThread });
  latestSend.current = { sendMessage, mergedThread };

  const resendMessage = useCallback(
    async (id: string, notice: string, surface?: "sidecar") => {
      const owner = viewOwner.current;
      if (
        owner.threadId !== id ||
        pendingResend.current === owner ||
        sendInFlightRef.current
      )
        return;
      const active = () => owner.active && owner === viewOwner.current;
      pendingResend.current = owner;
      try {
        const response = await fetch(
          `${getBackendBaseURL()}/api/threads/${encodeURIComponent(id)}/runs/resend/prepare`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "include",
            body: JSON.stringify({ message_id: notice }),
          },
        );
        if (!response.ok) throw new Error();
        const source = (await response.json()) as {
          text: string;
          files: FileInMessage[];
          knowledge_scope: Record<string, unknown> | null;
          starter?: string | null;
        };
        if (
          typeof source.text !== "string" ||
          !Array.isArray(source.files) ||
          source.knowledge_scope === undefined
        )
          throw new Error();
        const { sendMessage: send, mergedThread: current } = latestSend.current;
        if (
          !active() ||
          current.isLoading ||
          resendTarget(current.messages) !== notice
        )
          return;
        await send(id, { text: source.text, files: [] }, undefined, {
          callerReportsAdmissionFailure: true,
          savedFiles: source.files,
          additionalKwargs: {
            // Start a separate side-chat turn, without the active edit or quotes.
            ...(surface === "sidecar" ? { sidecar_visible_message: true } : {}),
            ...(source.files.length ? { files: source.files } : {}),
            // Null explicitly preserves an unscoped turn if an agent acquired a default.
            knowledge_scope: source.knowledge_scope,
            ...(source.starter ? { starter: source.starter } : {}),
            resend_of: notice,
          },
        });
      } catch (error) {
        if (!active()) return;
        if (isNoModelRefusal(error) && reportAdmissionFailure(error, id))
          return;
        toast.error(t.reply.againFailed);
      } finally {
        if (pendingResend.current === owner) pendingResend.current = null;
      }
    },
    [reportAdmissionFailure, t],
  );

  const stoppedSubmission =
    stoppedBeforeReply?.owner === viewOwner.current
      ? stoppedBeforeReply.submission
      : undefined;

  return {
    thread: mergedThread,
    stoppedBeforeReply: stoppedSubmission && {
      messageId: stoppedSubmission.messageId,
      again: () => {
        void sendMessage(
          stoppedSubmission.threadId,
          stoppedSubmission.message,
          stoppedSubmission.context,
          { ...stoppedSubmission.options, onVisible: undefined },
        ).catch(() => undefined);
      },
    },
    composerSendFailure:
      composerFailure?.threadId === currentViewThreadId
        ? composerFailure.kind
        : null,
    clearComposerSendFailure,
    sentTurn,
    sendMessage,
    resendMessage,
    regenerateMessage,
    editAndRegenerateMessage,
    isUploading,
    isHistoryLoading,
    historyLoadFailed,
    replyIssues: Object.values(replyIssues).filter(
      (issue) => issue.threadId === currentViewThreadId,
    ),
    messageTimes,
    hasMoreHistory,
    loadMoreHistory,
    runRefusal:
      runRefusal?.threadId === currentViewThreadId ? runRefusal : null,
    agentRunRefusal:
      agentRunRefusal?.threadId === currentViewThreadId
        ? agentRunRefusal
        : null,
    sendInput,
    isSendingRunInput:
      sendingRunInput?.view === runInputView && !sendingRunInput.signal.aborted,
    runInputs: runInputsActive
      ? reconcileRunInputs(
          inputQuery.data?.items ?? EMPTY_RUN_INPUTS,
          thread.values.applied_run_inputs,
          thread.messages,
        )
      : EMPTY_RUN_INPUTS,
    canSendInput: inputActiveRunId !== null,
    canSteerInput:
      inputActiveRunId !== null &&
      (activeRunInputModes?.includes("steer") ?? true),
    activeRunId: inputActiveRunId ?? undefined,
    activeRunStartedAt,
    networkOutcomes: new Map<string, NetworkOutcome>([
      ...savedNetworkOutcomes,
      ...Array.from(
        expiredByConversation.get(
          JSON.stringify([agentInstanceId, currentViewThreadId]),
        ) ?? [],
        (id) => [id, "expired"] as const,
      ),
    ]),
    refusedNetworkRequests:
      refusedNetworkByConversation.get(
        JSON.stringify([agentInstanceId, currentViewThreadId]),
      ) ?? EMPTY_REFUSED_NETWORK_REQUESTS,
  } as const;
}

type ThreadHistoryOptions = {
  enabled?: boolean;
  initialReadDeadline?: boolean;
  pendingSupersededRunIds?: ReadonlySet<string>;
};

export const THREAD_HISTORY_QUERY_POLICY = {
  refetchOnWindowFocus: false,
  staleTime: 5 * 60 * 1_000,
} as const;

class ThreadHistoryReadError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export function useThreadHistory(
  threadId: string,
  {
    enabled = true,
    initialReadDeadline = false,
    pendingSupersededRunIds,
  }: ThreadHistoryOptions = {},
) {
  const { t } = useI18n();
  const historyQuery = useInfiniteQuery<
    ThreadMessagesPageResponse,
    Error,
    InfiniteData<ThreadMessagesPageResponse>,
    ReturnType<typeof threadHistoryQueryKey>,
    number | null
  >({
    ...THREAD_HISTORY_QUERY_POLICY,
    queryKey: threadHistoryQueryKey(threadId),
    enabled: enabled && Boolean(threadId),
    initialPageParam: null,
    // An opening conversation says within ten seconds that it could not be
    // loaded, so it does not take the query library's tries (any refusal, 7 s
    // of pauses).
    retry: initialReadDeadline ? lostReadRetry.retry : undefined,
    retryDelay: initialReadDeadline ? lostReadRetry.retryDelay : undefined,
    queryFn: async ({ pageParam, signal }) => {
      const url = buildThreadMessagesPageUrl(
        getBackendBaseURL(),
        threadId,
        pageParam ?? undefined,
      );
      const response = await fetch(url, {
        method: "GET",
        headers: {
          "Content-Type": "application/json",
        },
        credentials: "include",
        signal:
          initialReadDeadline && pageParam === null
            ? AbortSignal.any([signal, AbortSignal.timeout(7_500)])
            : signal,
      });
      if (!response.ok) {
        throw new ThreadHistoryReadError(
          await readResponseErrorMessage(response, response.statusText),
          response.status,
        );
      }
      return parseThreadMessagesPageResponse(await response.json());
    },
    getNextPageParam: getThreadHistoryNextPageParam,
  });

  const currentMessageRows = useMemo(
    () => flattenThreadHistoryPages(historyQuery.data?.pages ?? []),
    [historyQuery.data?.pages],
  );
  const [retainedHistory, setRetainedHistory] = useState<{
    threadId: string;
    rows: RunMessage[];
  }>({ threadId, rows: EMPTY_RUN_MESSAGES });
  const previousRows =
    retainedHistory.threadId === threadId
      ? retainedHistory.rows
      : EMPTY_RUN_MESSAGES;
  const pages = historyQuery.data?.pages ?? [];
  const isAuthoritativeComplete =
    historyQuery.isSuccess &&
    !historyQuery.isFetching &&
    pages.length > 0 &&
    pages.at(-1)?.has_more === false;
  const messageRows = useMemo(
    () =>
      reconcileThreadHistoryRows(
        previousRows,
        currentMessageRows,
        isAuthoritativeComplete,
      ),
    [currentMessageRows, isAuthoritativeComplete, previousRows],
  );

  useEffect(() => {
    setRetainedHistory((current) => {
      if (current.threadId === threadId && current.rows === messageRows) {
        return current;
      }
      return { threadId, rows: messageRows };
    });
  }, [messageRows, threadId]);

  const messages = useMemo(() => {
    return buildVisibleHistoryMessages(
      messageRows,
      pendingSupersededRunIds ?? new Set<string>(),
    );
  }, [messageRows, pendingSupersededRunIds]);
  const messageTimes = useMemo(
    () => timesOfMessages(messageRows),
    [messageRows],
  );
  const networkOutcomes = useMemo(() => {
    const outcomes = new Map<string, NetworkOutcome>();
    for (const row of messageRows) {
      if (
        (row.network_outcome !== "expired" &&
          row.network_outcome !== "unapplied") ||
        pendingSupersededRunIds?.has(row.run_id)
      )
        continue;
      const input =
        extractHumanInputResponse(row.content) ??
        extractHumanInputRequest(row.content);
      if (input?.source === "sandbox_network")
        outcomes.set(input.request_id, row.network_outcome);
    }
    return outcomes;
  }, [messageRows, pendingSupersededRunIds]);

  useEffect(() => {
    if (historyQuery.error && !initialReadDeadline) {
      console.error(historyQuery.error);
      toast.error(t.chat.conversationLoadFailed);
    }
  }, [historyQuery.error, initialReadDeadline, t]);

  const { fetchNextPage } = historyQuery;
  const loadMore = useCallback(async () => {
    const result = await fetchNextPage();
    return !result.isFetchNextPageError;
  }, [fetchNextPage]);

  return {
    messages,
    networkOutcomes,
    messageTimes,
    // A further try waits while the tab is hidden; that is still loading.
    loading:
      historyQuery.isLoading ||
      (historyQuery.isPending && historyQuery.isPaused) ||
      historyQuery.isFetchingNextPage,
    initialFailure: historyQuery.isError && !historyQuery.data,
    hasMore: Boolean(historyQuery.hasNextPage),
    loadMore,
  };
}

export function useThreads(
  params: ThreadSearchParams = DEFAULT_THREAD_SEARCH_PARAMS,
) {
  const apiClient = getAPIClient();
  return useQuery<AgentThread[]>({
    ...buildThreadsSearchQueryOptions(apiClient, params),
  });
}

export const INFINITE_THREADS_PAGE_SIZE = 50;

export const INFINITE_THREADS_QUERY_KEY_PREFIX = [
  "threads",
  "searchInfinite",
] as const;

const INFINITE_THREADS_NEXT_PAGE_PARAM = Symbol(
  "deerflow.infiniteThreads.nextPageParam",
);

type InfiniteThreadsParams = Omit<
  Parameters<ThreadsClient["search"]>[0],
  "limit" | "offset"
>;

type InfiniteThreadsSearchClient = {
  threads: {
    search: ThreadsClient["search"];
  };
};

type InfiniteThreadsPageWithNextParam = AgentThread[] & {
  [INFINITE_THREADS_NEXT_PAGE_PARAM]?: number;
};

function annotateInfiniteThreadsPage(
  page: AgentThread[],
  nextPageParam: number | undefined,
): AgentThread[] {
  if (nextPageParam !== undefined) {
    Reflect.set(page, INFINITE_THREADS_NEXT_PAGE_PARAM, nextPageParam);
  }
  return page;
}

export async function fetchInfiniteThreadsPage(
  apiClient: InfiniteThreadsSearchClient,
  params: InfiniteThreadsParams,
  pageParam: number,
  pageSize: number = INFINITE_THREADS_PAGE_SIZE,
  signal?: AbortSignal,
): Promise<AgentThread[]> {
  const threads: AgentThread[] = [];
  let offset = pageParam;
  let nextPageParam: number | undefined;

  while (threads.length < pageSize) {
    const currentLimit = pageSize - threads.length;
    const response = (await apiClient.threads.search<AgentThreadState>({
      ...params,
      limit: currentLimit,
      offset,
      ...(signal && { signal }),
    })) as AgentThread[];

    threads.push(...filterThreadSearchResults(response, params));
    offset += response.length;

    if (response.length < currentLimit) {
      nextPageParam = undefined;
      break;
    }

    nextPageParam = offset;
  }

  return annotateInfiniteThreadsPage(threads, nextPageParam);
}

export function getInfiniteThreadsNextPageParam(
  lastPage: AgentThread[],
  allPages: AgentThread[][],
  pageSize: number = INFINITE_THREADS_PAGE_SIZE,
): number | undefined {
  const annotatedNextPageParam = Reflect.get(
    lastPage as InfiniteThreadsPageWithNextParam,
    INFINITE_THREADS_NEXT_PAGE_PARAM,
  );
  if (typeof annotatedNextPageParam === "number") {
    return annotatedNextPageParam;
  }

  if (lastPage.length < pageSize) {
    return undefined;
  }
  return allPages.reduce((sum, page) => sum + page.length, 0);
}

export function mapInfiniteThreadsCache(
  oldData: InfiniteData<AgentThread[]> | undefined,
  mapper: (thread: AgentThread) => AgentThread,
): InfiniteData<AgentThread[]> | undefined {
  if (!oldData) {
    return oldData;
  }
  return {
    ...oldData,
    pages: oldData.pages.map((page) => page.map(mapper)),
  };
}

export function filterInfiniteThreadsCache(
  oldData: InfiniteData<AgentThread[]> | undefined,
  predicate: (thread: AgentThread) => boolean,
): InfiniteData<AgentThread[]> | undefined {
  if (!oldData) {
    return oldData;
  }
  return {
    ...oldData,
    pages: oldData.pages.map((page) => page.filter(predicate)),
  };
}

function mergeThreadMetadata(
  thread: AgentThread,
  metadata: ThreadMetadataPatch,
): AgentThread {
  return {
    ...thread,
    metadata: {
      ...(thread.metadata ?? {}),
      ...metadata,
    },
  };
}

function mergeThreadTitle(thread: AgentThread, title: string): AgentThread {
  return {
    ...thread,
    values: {
      ...thread.values,
      title,
    },
  };
}

function getThreadSnapshotCacheFilters(threadId: string) {
  return {
    search: {
      queryKey: ["threads", "search"],
      exact: false,
    },
    infiniteSearch: {
      queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      exact: false,
    },
    metadata: {
      queryKey: ["thread", "metadata", threadId],
      exact: false,
    },
  } as const;
}

function setThreadInCaches(
  queryClient: QueryClient,
  threadId: string,
  mapper: (thread: AgentThread) => AgentThread,
): void {
  const filters = getThreadSnapshotCacheFilters(threadId);

  queryClient.setQueriesData(
    filters.search,
    (oldData: Array<AgentThread> | undefined) => {
      if (!oldData) {
        return oldData;
      }
      return oldData.map((thread) =>
        thread.thread_id === threadId ? mapper(thread) : thread,
      );
    },
  );
  queryClient.setQueriesData(
    filters.infiniteSearch,
    (oldData: InfiniteData<AgentThread[]> | undefined) =>
      mapInfiniteThreadsCache(oldData, (thread) =>
        thread.thread_id === threadId ? mapper(thread) : thread,
      ),
  );
  queryClient.setQueriesData(
    filters.metadata,
    (oldData: AgentThread | null | undefined) =>
      oldData ? mapper(oldData) : oldData,
  );
}

function setThreadMetadataInCaches(
  queryClient: QueryClient,
  threadId: string,
  metadata: ThreadMetadataPatch,
) {
  setThreadInCaches(queryClient, threadId, (thread) =>
    mergeThreadMetadata(thread, metadata),
  );
}

export function setThreadTitleInCaches(
  queryClient: QueryClient,
  threadId: string,
  title: string,
): void {
  setThreadInCaches(queryClient, threadId, (thread) =>
    mergeThreadTitle(thread, title),
  );
}

const recentThreadsParams: InfiniteThreadsParams = {
  sortBy: "updated_at",
  sortOrder: "desc",
  select: ["thread_id", "updated_at", "values", "metadata"],
};

export const recentThreadsQueryKey = [
  ...INFINITE_THREADS_QUERY_KEY_PREFIX,
  recentThreadsParams,
] as const;

export function useInfiniteThreads(params = recentThreadsParams) {
  const apiClient = getAPIClient();
  const queryClient = useQueryClient();
  return useInfiniteQuery<
    AgentThread[],
    Error,
    InfiniteData<AgentThread[]>,
    readonly unknown[],
    number
  >({
    queryKey: [...INFINITE_THREADS_QUERY_KEY_PREFIX, params],
    initialPageParam: 0,
    queryFn: async (context) => {
      const { pageParam } = context;
      if (params !== recentThreadsParams) {
        return fetchInfiniteThreadsPage(apiClient, params, pageParam);
      }

      const { signal } = context;
      const status = recentChatReadStatus(queryClient, pageParam !== 0);
      const deadline = setTimeout(() => {
        if (!signal.aborted) status.setFailed(true);
      }, 10000);
      // An HTTP failure can be hidden inside the SDK's existing retry cycle.
      const stopObserving = observeThreadSearchFailure(signal, () =>
        status.setFailed(true),
      );
      try {
        const page = await fetchInfiniteThreadsPage(
          apiClient,
          params,
          pageParam,
          INFINITE_THREADS_PAGE_SIZE,
          signal,
        );
        if (!signal.aborted) status.setFailed(false);
        return page;
      } finally {
        clearTimeout(deadline);
        stopObserving();
      }
    },
    getNextPageParam: (lastPage, allPages) =>
      getInfiniteThreadsNextPageParam(lastPage, allPages),
    refetchOnWindowFocus: false,
  });
}

export function useThreadRuns(
  threadId?: string,
  {
    enabled = true,
    refetchInterval = false,
  }: { enabled?: boolean; refetchInterval?: number | false } = {},
) {
  const apiClient = getAPIClient();
  return useQuery<Run[]>({
    queryKey: ["thread", threadId],
    queryFn: async () => {
      if (!threadId) {
        return [];
      }
      const response = await apiClient.runs.list(threadId);
      return response;
    },
    enabled: enabled && Boolean(threadId),
    refetchOnWindowFocus: false,
    refetchInterval,
  });
}

export function useThreadMetadata(
  threadId?: string | null,
  {
    enabled = true,
    isMock = false,
  }: { enabled?: boolean; isMock?: boolean } = {},
) {
  const apiClient = getAPIClient(isMock);
  return useQuery<AgentThread | null>({
    queryKey: ["thread", "metadata", threadId, isMock],
    queryFn: async () => {
      if (!threadId) {
        return null;
      }
      try {
        const response = await apiClient.threads.get(threadId);
        return response as AgentThread;
      } catch (error) {
        if (isThreadMissingError(error)) {
          return null;
        }
        throw error;
      }
    },
    enabled: enabled && Boolean(threadId),
    retry: false,
    refetchOnWindowFocus: false,
  });
}

export function useThreadTokenUsage(
  threadId?: string | null,
  { enabled = true }: { enabled?: boolean } = {},
) {
  return useQuery<ThreadTokenUsageResponse | null>({
    queryKey: threadTokenUsageQueryKey(threadId),
    queryFn: async () => {
      if (!threadId) {
        return null;
      }
      return fetchThreadTokenUsage(threadId);
    },
    enabled: enabled && Boolean(threadId),
    retry: false,
    refetchOnWindowFocus: false,
    // Keep same-thread data visible during refetches without carrying usage
    // from the previous route into a newly selected thread.
    placeholderData: (previous) =>
      retainThreadTokenUsagePlaceholder(previous, threadId),
  });
}

export function useBranchThread() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      threadId,
      messageId,
      messageIds,
      title,
    }: {
      threadId: string;
      messageId: string;
      messageIds?: string[];
      title?: string;
    }) => branchThreadFromTurn(threadId, { messageId, messageIds, title }),
    onSuccess(response, { threadId }) {
      void queryClient.invalidateQueries({
        queryKey: ["thread", "metadata", response.thread_id],
      });
      void queryClient.invalidateQueries({
        queryKey: ["thread", "metadata", threadId],
      });
      void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
      void queryClient.invalidateQueries({
        queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      });
    },
  });
}

export function usePinThread() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      threadId,
      pinned,
    }: {
      threadId: string;
      pinned: boolean;
    }) =>
      patchThread(threadId, {
        metadata: { [THREAD_PINNED_METADATA_KEY]: pinned },
      }),
    onSuccess(response, { threadId, pinned }) {
      setThreadMetadataInCaches(queryClient, threadId, {
        ...(response.metadata ?? {}),
        [THREAD_PINNED_METADATA_KEY]: pinned,
      });
    },
    onSettled() {
      void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
      void queryClient.invalidateQueries({
        queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      });
    },
  });
}

export function useRunDetail(
  threadId: string,
  runId: string,
  { immutableMetadataOnly = false }: { immutableMetadataOnly?: boolean } = {},
) {
  const client = useQueryClient();
  return useQuery<Run>({
    queryKey: ["thread", threadId, "run", runId],
    initialData: () =>
      client
        .getQueryData<Run[]>(["thread", threadId])
        ?.find((run) => run.thread_id === threadId && run.run_id === runId),
    initialDataUpdatedAt: () =>
      client.getQueryState(["thread", threadId])?.dataUpdatedAt,
    queryFn: ({ signal }) =>
      getAPIClient().runs.get(threadId, runId, { signal }),
    // The origin receipt is immutable. A remount can recover a failed lookup.
    staleTime: immutableMetadataOnly ? Infinity : undefined,
    retry: immutableMetadataOnly ? false : undefined,
    refetchOnWindowFocus: false,
  });
}

async function deleteLocalThreadData(threadId: string, signal: AbortSignal) {
  const response = await fetch(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}`,
    {
      method: "DELETE",
      signal,
    },
  );

  // A 404 means the thread is already gone — the desired end state. The prior
  // `apiClient.threads.delete` call hits the same gateway handler (nginx
  // rewrites /api/langgraph/threads/* to /api/threads/*) and removes the
  // thread_meta row, so this second delete's ownership guard 404s. Treat it as
  // success to keep the delete idempotent.
  if (!response.ok && response.status !== 404) {
    const error = await response
      .json()
      .catch(() => ({ detail: "Failed to delete local thread data." }));
    throw new Error(error.detail ?? "Failed to delete local thread data.");
  }
}

async function deleteThreadEverywhere(
  apiClient: ThreadDeleteClient,
  threadId: string,
  assertActive: () => void,
  signal: AbortSignal,
) {
  await deleteRemoteThread(apiClient, threadId, assertActive, signal);
  assertActive();
  await deleteLocalThreadData(threadId, signal);
  assertActive();
}

async function deleteRemoteThread(
  apiClient: ThreadDeleteClient,
  threadId: string,
  assertActive: () => void,
  signal: AbortSignal,
) {
  assertActive();
  try {
    await apiClient.threads.delete(threadId, { signal });
  } catch (error) {
    assertActive();
    // The SDK exposes HTTP errors as Error instances with a numeric status.
    // A prior attempt can have deleted the remote row before cleanup failed.
    if (
      !(error instanceof Error && "status" in error && error.status === 404)
    ) {
      throw error;
    }
  }
  assertActive();
}

export async function findSidecarThreadIdsForParent(
  apiClient: ThreadSidecarSearchClient,
  parentThreadId: string,
  assertActive: () => void = () => undefined,
  signal?: AbortSignal,
) {
  const threadIds: string[] = [];
  const limit = 100;
  let offset = 0;

  while (true) {
    assertActive();
    const response = await apiClient.threads.search({
      metadata: {
        [SIDECAR_METADATA_KEY]: true,
        parent_thread_id: parentThreadId,
      },
      limit,
      offset,
      sortBy: "updated_at",
      sortOrder: "desc",
      select: ["thread_id", "metadata"],
      ...(signal ? { signal } : {}),
    });
    assertActive();

    for (const thread of response) {
      if (
        isSidecarThread(thread) &&
        thread.metadata?.parent_thread_id === parentThreadId
      ) {
        threadIds.push(thread.thread_id);
      }
    }

    if (response.length < limit) {
      break;
    }
    offset += response.length;
  }

  return threadIds;
}

async function deleteSidecarThreadsForParent(
  apiClient: ThreadDeleteClient,
  parentThreadId: string,
  assertActive: () => void,
  signal: AbortSignal,
) {
  let sidecarThreadIds: string[];
  try {
    sidecarThreadIds = await findSidecarThreadIdsForParent(
      apiClient,
      parentThreadId,
      assertActive,
      signal,
    );
  } catch (err) {
    assertActive();
    console.warn(
      `Failed to look up sidecar threads for parent ${parentThreadId}; skipping cascade cleanup. Orphaned sidecar threads may remain.`,
      err,
    );
    return [];
  }

  const results = await Promise.allSettled(
    sidecarThreadIds.map((threadId) =>
      deleteThreadEverywhere(apiClient, threadId, assertActive, signal),
    ),
  );
  assertActive();

  const failedDeletions = results
    .map((result, index) =>
      result.status === "rejected"
        ? { threadId: sidecarThreadIds[index], reason: result.reason }
        : null,
    )
    .filter((entry): entry is { threadId: string; reason: unknown } =>
      Boolean(entry),
    );

  if (failedDeletions.length > 0) {
    console.warn(
      `Failed to delete ${failedDeletions.length} sidecar thread(s) for parent ${parentThreadId}; orphaned sidecar threads may remain.`,
      failedDeletions,
    );
  }

  return sidecarThreadIds.filter((_, index) => {
    return results[index]?.status === "fulfilled";
  });
}

export function useDeleteThread() {
  const queryClient = useQueryClient();
  const lifetime = useFileActionLifetime();
  const apiClient = getAPIClient() as ThreadDeleteClient;
  return useMutation({
    mutationFn: async ({
      threadId,
      onRemoteDeleted,
    }: {
      threadId: string;
      onRemoteDeleted?: () => void;
    }) => {
      const signal = lifetime.signal;
      const assertActive = () => {
        signal.throwIfAborted();
        if (!lifetime.active)
          throw new Error("The conversation's workspace is no longer active.");
      };
      const deletedSidecarThreadIds = await deleteSidecarThreadsForParent(
        apiClient,
        threadId,
        assertActive,
        signal,
      );
      await deleteRemoteThread(apiClient, threadId, assertActive, signal);
      assertActive();
      // The remote delete has removed searchable words, even if local cleanup stalls.
      void queryClient.resetQueries({ queryKey: ["workspace-search"] });
      onRemoteDeleted?.();
      assertActive();
      await deleteLocalThreadData(threadId, signal);
      assertActive();
      return deletedSidecarThreadIds;
    },
    onSuccess(deletedSidecarThreadIds, { threadId }) {
      if (!lifetime.active) return;
      const deletedThreadIds = new Set([threadId, ...deletedSidecarThreadIds]);
      queryClient.setQueriesData(
        {
          queryKey: ["threads", "search"],
          exact: false,
        },
        (oldData: Array<AgentThread> | undefined) => {
          if (oldData == null) {
            return oldData;
          }
          return oldData.filter((t) => !deletedThreadIds.has(t.thread_id));
        },
      );
      queryClient.setQueriesData(
        {
          queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
          exact: false,
        },
        (oldData: InfiniteData<AgentThread[]> | undefined) =>
          filterInfiniteThreadsCache(
            oldData,
            (t) => !deletedThreadIds.has(t.thread_id),
          ),
      );
    },

    onSettled() {
      if (!lifetime.active) return;
      void queryClient.invalidateQueries({ queryKey: ["threads", "search"] });
      void queryClient.invalidateQueries({
        queryKey: INFINITE_THREADS_QUERY_KEY_PREFIX,
      });
    },
  });
}

export function useRenameThread() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      threadId,
      title,
    }: {
      threadId: string;
      title: string;
    }) => patchThread(threadId, { title }),
    async onSuccess(_, { threadId, title }) {
      const filters: QueryFilters[] = Object.values(
        getThreadSnapshotCacheFilters(threadId),
      );

      // Prevent pre-rename snapshot requests from restoring the stale title.
      await Promise.all(
        filters.map((filter) => queryClient.cancelQueries(filter)),
      );
      setThreadTitleInCaches(queryClient, threadId, title);
      for (const filter of filters) {
        void queryClient.invalidateQueries(filter);
      }
    },
  });
}
