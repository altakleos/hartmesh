import { request, write } from "@/core/agent-instances/api";
import { getBackendBaseURL } from "@/core/config";
import type { ServiceQuestionView } from "@/core/messages/service-question";
import { leaving } from "@/core/threads/kept-draft";

import { signInReturnPath } from "./presentation";
import type {
  ClientSetup,
  Connection,
  Connections,
  ConnectionState,
  PrivateAccounts,
  ProviderApp,
  Scope,
  ServiceChoice,
  ServiceView,
} from "./types";
const base = () => getBackendBaseURL() + "/api/connections";
const service = (id: string) => base() + "/" + encodeURIComponent(id);
/** A service's question in a conversation, as the route lets this reader see it. */
export function loadServiceQuestion(
  threadId: string,
  requestId: string,
  signal?: AbortSignal,
) {
  return request<ServiceQuestionView>(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/service-questions/${encodeURIComponent(requestId)}`,
    { signal },
  );
}
export function loadConnections(signal?: AbortSignal, returned = false) {
  return request<Connections>(base() + (returned ? "?returned=1" : ""), {
    signal,
  });
}
/** The address to open, if a browser may be sent there. */
export function signInTarget(authorize_url: string) {
  const target = new URL(authorize_url);
  if (target.protocol !== "https:" || target.username || target.password)
    throw new Error("Invalid sign-in destination");
  return target.href;
}
export async function signIn(
  id: string,
  scope: Scope,
  settings: boolean,
  signal: AbortSignal,
  navigate: (target: string) => void = (target) =>
    window.location.assign(target),
  /** For a first connection of the company's, or with ``synth``: without it the saved one stays. */
  choice?: ServiceChoice,
  /** Switch the service on together with the connection. */
  switchOn = false,
  /** The synth to switch the account on for, once it is connected. */
  synth?: string,
) {
  const return_to = signInReturnPath(
    window.location.pathname,
    window.location.search,
    settings,
  );
  const { authorize_url } = await write<{ authorize_url: string }>(
    service(id) + "/sign-in",
    "POST",
    {
      scope,
      return_to,
      ...(choice && { choice }),
      ...(switchOn && { switch_on: true }),
      ...(synth && { synth }),
    },
    signal,
  );
  const target = signInTarget(authorize_url);
  if (signal.aborted) return;
  if ((await leaving()) && !signal.aborted) navigate(target);
}
export function checkConnection(id: string, scope: Scope, signal: AbortSignal) {
  return request<{
    state: ConnectionState;
    problem:
      | "timeout"
      | "unreachable"
      | "not-mcp"
      | "refused"
      | "sign-in-unreachable"
      | null;
  }>(service(id) + "/check?scope=" + scope, { method: "POST", signal });
}
export function disconnect(id: string, scope: Scope, signal: AbortSignal) {
  return request<{ revoked: boolean | null }>(service(id) + "?scope=" + scope, {
    method: "DELETE",
    signal,
  });
}
export const saveKey = (
  id: string,
  fields: Record<string, string>,
  signal: AbortSignal,
  choice?: ServiceChoice,
  switchOn = false,
) => {
  const named = new URLSearchParams({
    ...(choice && { choice }),
    ...(switchOn && { switch_on: "true" }),
  }).toString();
  return write<Connection | null>(
    // The body belongs to the service: it holds its fields and nothing else.
    service(id) + "/key" + (named && "?" + named),
    "PUT",
    fields,
    signal,
  );
};
/** For a connection that is there; it never makes one. */
export const chooseForCompany = (
  id: string,
  choice: ServiceChoice,
  signal: AbortSignal,
) => write<unknown>(service(id) + "/choice", "PUT", { choice }, signal);
export const switchService = (
  id: string,
  enabled: boolean,
  signal: AbortSignal,
) =>
  write<Omit<ServiceView, "connection_count">>(
    base() + "/services/" + encodeURIComponent(id),
    "PUT",
    { enabled },
    signal,
  );
const client = (key: string) => base() + "/clients/" + encodeURIComponent(key);
export const saveClient = (
  key: string,
  id: string,
  secret: string,
  signal: AbortSignal,
) =>
  write<Pick<ClientSetup, "client_id" | "set_by" | "set_at">>(
    client(key),
    "PUT",
    secret ? { client_id: id, client_secret: secret } : { client_id: id },
    signal,
  );
/** `kept`: only as an old app, and not if it came back into use meanwhile. */
export const removeClient = (key: string, signal: AbortSignal, kept = false) =>
  request(client(key) + (kept ? "?kept=true" : ""), {
    method: "DELETE",
    signal,
  });
export const chooseApp = (
  key: string,
  use: ProviderApp["in_use"],
  signal: AbortSignal,
) =>
  write<{ app: ProviderApp | null }>(
    client(key) + "/app",
    "PUT",
    { use },
    signal,
  );
export const allowPrivateAccounts = (
  key: string,
  allowed: boolean,
  signal: AbortSignal,
) =>
  write<{ private_accounts: PrivateAccounts | null }>(
    client(key) + "/private-accounts",
    "PUT",
    { allowed },
    signal,
  );
