import type { AIMessage, Message } from "@langchain/langgraph-sdk";

type ToolCall = NonNullable<AIMessage["tool_calls"]>[number];
type CallMessage = Pick<Message, "additional_kwargs" | "response_metadata"> & {
  type?: unknown;
  tool_calls?: unknown;
};

function parseJSON(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value) as unknown;
  } catch {
    return undefined;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// A guard-authored reply is final even while the surrounding run is settling.
export function isGuardedStreamInterruption(
  message: Pick<CallMessage, "type" | "additional_kwargs">,
) {
  const marker = message.additional_kwargs?.model_length_termination;
  return (
    message.type === "ai" &&
    isRecord(marker) &&
    marker.detector === "stream_truncated_tool_call"
  );
}

// The stream reports the cut before the guard replaces the tool calls
// with a notice. Saved replies can carry just the guard's classification.
export function interruptedToolReply(message: CallMessage) {
  return (
    message.response_metadata?.stream_terminal_invalidated === true ||
    message.response_metadata?.stream_truncated === true ||
    isGuardedStreamInterruption(message)
  );
}

/**
 * The entries of a saved call list, or undefined when it cannot be read. An
 * omitted list means no calls; an unreadable one cannot establish that.
 */
export function readToolCallList(value: unknown): unknown[] | undefined {
  const calls = parseJSON(value ?? []);
  return Array.isArray(calls) ? calls : undefined;
}

function isToolCall(call: unknown): call is ToolCall {
  return (
    isRecord(call) &&
    typeof call.name === "string" &&
    call.name.trim() !== "" &&
    isRecord(call.args) &&
    (call.id == null || typeof call.id === "string")
  );
}

/**
 * The calls a message can show, live or saved. A list or its arguments saved
 * as complete JSON text are decoded; partial JSON is never repaired. A named
 * call without readable arguments keeps its place with empty ones. The calls
 * of a cut stream were never confirmed, so their text stays undecoded. The
 * message itself is left untouched.
 *
 * A decoded call says what was asked for, never that it happened: see
 * `isDecodedToolCall`.
 */
export function getToolCalls(message: CallMessage): ToolCall[] {
  if (message.type !== "ai") return [];
  const cut = interruptedToolReply(message);
  if (cut && typeof message.tool_calls === "string") return [];
  const calls = readToolCallList(message.tool_calls) ?? [];
  // Keep SDK arrays and provider metadata intact on the common path.
  if (calls.every(isToolCall)) return calls;

  return calls.flatMap((call): ToolCall[] => {
    if (isToolCall(call)) return [call];
    if (
      !isRecord(call) ||
      typeof call.name !== "string" ||
      !call.name.trim() ||
      (call.id != null && typeof call.id !== "string")
    )
      return [];
    const args = cut ? undefined : parseJSON(call.args);
    return [
      {
        name: call.name,
        args: isRecord(args) ? args : {},
        ...(typeof call.id === "string" ? { id: call.id } : {}),
        ...(call.type === "tool_call" ? { type: call.type } : {}),
      },
    ];
  });
}

/**
 * Whether `getToolCalls` had to rebuild this call. Unlike a call the SDK
 * assembled, it is not evidence of its own outcome: only a result is.
 */
export function isDecodedToolCall(message: CallMessage, call: ToolCall) {
  return !(
    Array.isArray(message.tool_calls) && message.tool_calls.includes(call)
  );
}

/**
 * Whether the message says this call looked something up in memory. Its mark
 * decides, never the tool's name: an installation may have a tool of its own
 * with the same one. A lookup's arguments and result are never shown.
 */
export function isMemoryLookup(message: CallMessage, callId?: string) {
  const ids: unknown = message.additional_kwargs?.deerflow_lookups;
  return !!callId && Array.isArray(ids) && ids.includes(callId);
}

/** Every ID in the list, including those of entries no step can show. */
export function getToolCallIds(value: unknown): string[] {
  return (readToolCallList(value) ?? []).flatMap((call) =>
    isRecord(call) && typeof call.id === "string" && call.id ? [call.id] : [],
  );
}

/** IDs that name more than one call, so a result could belong to either. */
export function repeatedToolCallIds(
  messages: readonly CallMessage[],
): ReadonlySet<string> {
  const seen = new Set<string>();
  const repeated = new Set<string>();
  for (const message of messages) {
    if (message.type !== "ai") continue;
    for (const id of getToolCallIds(message.tool_calls)) {
      if (seen.has(id)) repeated.add(id);
      seen.add(id);
    }
  }
  return repeated;
}

/** A decoded call takes a result only when its ID can mean no other call. */
export function hasUnclearResult(
  message: CallMessage,
  call: ToolCall,
  repeated: ReadonlySet<string>,
) {
  return !!call.id && repeated.has(call.id) && isDecodedToolCall(message, call);
}
