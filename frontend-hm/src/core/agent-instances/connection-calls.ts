import { useQuery } from "@tanstack/react-query";

import { getBackendBaseURL } from "@/core/config";
import type { Translations } from "@/core/i18n/locales/types";

import { request } from "./api";

export interface ConnectionCall {
  connection: string;
  outcome: string;
  reason: string | null;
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
    if (
      typeof id === "string" &&
      typeof connection === "string" &&
      typeof outcome === "string"
    )
      calls.set(id, {
        connection,
        outcome,
        reason: typeof reason === "string" ? reason : null,
      });
  }
  return calls;
}

export function useConnectionCall(
  threadId: string,
  runId: string,
  callId: string,
): ConnectionCall | null {
  // Every line of a run reads the same list, again when a new line appears.
  const query = useQuery({
    queryKey: ["connection-calls", threadId, runId],
    queryFn: ({ signal }) =>
      request<unknown>(
        `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/events?event_types=${encodeURIComponent("middleware:connection_call")}&limit=2000`,
        { signal },
      ).then(connectionCallsOf),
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
): string {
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
