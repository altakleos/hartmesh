import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { getBackendBaseURL } from "@/core/config";
import { fill } from "@/core/connections/presentation";
import type { Translations } from "@/core/i18n/locales/types";

import { request } from "./api";

export interface ConnectionCall {
  connection: string;
  outcome: string;
  reason: string | null;
  owner?: string;
  askAdministrator?: boolean;
}

const field = (value: unknown, key: string): unknown =>
  value && typeof value === "object" ? Reflect.get(value, key) : undefined;

/** The last thing a run recorded about each of its calls, by the call's id. */
export function connectionCallsOf(
  events: unknown,
): Map<string, ConnectionCall> {
  const calls = new Map<string, ConnectionCall>();
  if (!Array.isArray(events)) return calls;
  for (const event of events) {
    const changes = field(field(event, "content"), "changes");
    const id = field(changes, "call_id");
    const service = field(changes, "service_name");
    const connection =
      typeof service === "string" ? service : field(changes, "connection_name");
    const outcome = field(changes, "outcome");
    const reason = field(changes, "reason");
    const owner = field(changes, "owner_user_id");
    if (
      typeof id === "string" &&
      typeof connection === "string" &&
      typeof outcome === "string"
    )
      calls.set(id, {
        connection,
        ...(field(changes, "scope") === "personal" && typeof owner === "string"
          ? {
              owner,
              askAdministrator: field(changes, "ask_administrator") === true,
            }
          : {}),
        outcome,
        reason: typeof reason === "string" ? reason : null,
      });
  }
  return calls;
}

const CONNECTION_CALL_PAGE_SIZE = 2_000;

/** Read the run's receipts in the Gateway's ascending sequence order. */
export async function fetchConnectionCalls(
  threadId: string,
  runId: string,
  signal: AbortSignal,
): Promise<Map<string, ConnectionCall>> {
  const endpoint = `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/events`;
  const params = new URLSearchParams({
    event_types: "middleware:connection_call",
    limit: String(CONNECTION_CALL_PAGE_SIZE),
  });
  const calls = new Map<string, ConnectionCall>();
  let afterSeq = 0;

  for (;;) {
    signal.throwIfAborted();
    const page = await request<unknown>(`${endpoint}?${params}`, { signal });
    signal.throwIfAborted();
    if (!Array.isArray(page) || page.length > CONNECTION_CALL_PAGE_SIZE)
      throw new Error("Invalid connection receipt page");

    for (const [id, call] of connectionCallsOf(page)) calls.set(id, call);
    if (page.length < CONNECTION_CALL_PAGE_SIZE) return calls;

    const lastSeq = field(page.at(-1), "seq");
    if (
      typeof lastSeq !== "number" ||
      !Number.isSafeInteger(lastSeq) ||
      lastSeq <= afterSeq
    )
      throw new Error("Connection receipt cursor did not advance");
    afterSeq = lastSeq;
    params.set("after_seq", String(afterSeq));
  }
}

export function useConnectionCall(
  threadId: string,
  runId: string,
  callId: string,
): ConnectionCall | null {
  // Every line of a run reads the same list, again when a new line appears.
  const { user } = useAuth();
  const query = useQuery({
    queryKey: ["connection-calls", user?.id, threadId, runId],
    enabled: !!user,
    queryFn: ({ signal }) => fetchConnectionCalls(threadId, runId, signal),
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  return query.isError ? null : (query.data?.get(callId) ?? null);
}

/** What a tool call's line says about the connection it went through. */
export function connectionCallText(
  t: Translations,
  call: ConnectionCall,
  name: string,
  reader?: { viewer: string; person: string; product: string },
): string {
  if (call.owner) {
    if (!reader) return "";
    const own = reader.viewer === call.owner;
    const copy = t.connections.synth;
    const args = {
      person: reader.person,
      service: call.connection,
      name,
      product: reader.product,
    };
    if (call.outcome !== "refused" && call.outcome !== "failed")
      return fill(own ? copy.usedOwn : copy.usedOther, args);
    if (call.reason === "needs-reconnect")
      return own
        ? ""
        : fill(
            call.askAdministrator
              ? copy.otherAskAdministrator
              : copy.otherNeedsReconnect,
            args,
          );
    const refusals = own ? copy.ownCallRefused : copy.callRefused;
    return fill(
      call.reason && Object.hasOwn(refusals, call.reason)
        ? refusals[call.reason as keyof typeof refusals]
        : refusals.other,
      args,
    );
  }
  if (call.outcome !== "refused" && call.outcome !== "failed")
    return t.synths.conversation.usedCompany(call.connection);
  const copy = t.synths.connections.callRefused;
  switch (call.reason) {
    case "needs-reconnect":
      return "";
    case "no-longer-offered":
      return copy.noLongerOffered(call.connection);
    case "busy":
      return copy.busy(call.connection);
    case "tool-not-offered":
      return copy.toolNotOffered(call.connection);
    case "removed":
    case "switched-off":
      return copy.changed(call.connection);
    case "not-given":
      return copy.notSwitchedOn(call.connection, name);
    case "bad-token-format":
    case "needs-new-token":
      return copy.token(call.connection);
    case "address-not-public":
      return copy.address(call.connection);
    case "not-mcp":
      return copy.notConnection(call.connection);
    default:
      return copy.other(call.connection, name);
  }
}
