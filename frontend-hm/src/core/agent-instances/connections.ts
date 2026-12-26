import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { choiceName, fill } from "@/core/connections/presentation";
import type {
  ConnectionState,
  Localized,
  ServiceChoice,
  ServiceChoices,
  ServiceMark,
} from "@/core/connections/types";

import { instanceBaseURL, request, write } from "./api";
import { hasCeiling } from "./presentation";

export type ConnectionReason =
  | "app-unavailable"
  | "private-not-allowed"
  | "needs-reconnect"
  | "no-longer-offered"
  | "switched-off"
  | "not-remote"
  | "per-person-credentials"
  | "per-request-credentials"
  | "agent-credential"
  | "long-running"
  | "ambiguous";
interface VisibleConnection extends ServiceMark {
  name: string;
  service_name?: string | null;
  /** What the owner chose, or null while it is off or nothing readable is there. */
  choice?: ServiceChoice | null;
  /** What an administrator chose for the company's account. */
  company_choice?: ServiceChoice | null;
  /** The words for both, where this service has a choice. */
  choices?: ServiceChoices | null;
}
/** What really holds: the stricter of both, or null where that is not known. */
export function heldChoice(
  row: Pick<AgentConnection, "choice" | "company_choice">,
): ServiceChoice | null {
  if (!row.choice || !row.company_choice) return null;
  return row.choice === "with" ? row.company_choice : "without";
}
export interface ManagedConnection extends VisibleConnection {
  id: string;
  host: string;
  /** Typed by an administrator, or for a listed service what the model reads. */
  description: string;
  service_description?: Localized | null;
  service_id?: string | null;
  account_label?: string | null;
  given: boolean;
  given_at: string | null;
  given_by: string | null;
  can_give: boolean;
  reason: ConnectionReason | null;
  limited?: boolean;
  limit_note?: Localized | null;
}
export type AgentConnection = VisibleConnection | ManagedConnection;
export interface ConnectionList {
  connections: AgentConnection[];
}
export function isManaged(row: AgentConnection): row is ManagedConnection {
  return "id" in row;
}
export function activeConnections(rows: AgentConnection[]) {
  return rows.filter(
    (row) => !isManaged(row) || (row.given && row.reason === null),
  );
}
export function activeConnectionNames(rows: AgentConnection[]) {
  return activeConnections(rows).map((row) => row.service_name ?? row.name);
}
/** The same, each with what holds for it where its service has a choice. */
export function activeConnectionsWithChoice(
  rows: AgentConnection[],
  named: string,
  language: keyof Localized,
  product: string,
) {
  return activeConnections(rows).map((row) => {
    const service = row.service_name ?? row.name;
    const choice = choiceName(row.choices, heldChoice(row), language, {
      service,
      product,
    });
    return choice ? fill(named, { service, choice }) : service;
  });
}
export function useInstanceConnections(
  instance: { id: string; generation: number; access?: string },
  refreshWhileVisible = false,
) {
  const { user } = useAuth();
  const key = [
    "agent-instances",
    user?.id,
    user?.system_role,
    user?.permissions,
    instance.id,
    "connections",
    instance.generation,
    instance.access,
  ] as const;
  const query = useQuery({
    queryKey: key,
    enabled: !!user && hasCeiling(user.permissions, "agents:read"),
    queryFn: ({ signal }) =>
      request<ConnectionList>(instanceBaseURL(instance.id) + "/connections", {
        signal,
      }),
    retry: false,
    refetchOnWindowFocus: "always",
    refetchInterval: refreshWhileVisible ? 30_000 : false,
  });
  return {
    query,
    key,
    scope: JSON.stringify(key),
    data: !query.isError ? query.data : undefined,
  };
}
export function setConnection(
  instance: string,
  id: string,
  give: boolean,
  signal: AbortSignal,
  choice?: ServiceChoice,
) {
  const url =
    instanceBaseURL(instance) + "/connections/" + encodeURIComponent(id);
  return give && choice
    ? write<void>(url, "PUT", { choice }, signal)
    : request<void>(url, { method: give ? "PUT" : "DELETE", signal });
}

/** For a connection that is switched on; it never switches one on. */
export function chooseConnection(
  instance: string,
  id: string,
  choice: ServiceChoice,
  signal: AbortSignal,
) {
  return write<void>(
    instanceBaseURL(instance) +
      "/connections/" +
      encodeURIComponent(id) +
      "/choice",
    "PUT",
    { choice },
    signal,
  );
}

export interface PersonalGrant extends ServiceMark {
  service_id: string;
  name: string;
  account_label: string | null;
  state: ConnectionState;
  granted: boolean;
  granted_at: string | null;
  /** What was saved, or null where nothing readable is. Absent where nothing can be chosen and nothing is held back. */
  choice?: ServiceChoice | null;
  /** The words for both, where this service has a choice. */
  choices?: ServiceChoices | null;
  limited: boolean;
  limit_note?: Localized | null;
}

export interface PersonalGrantList {
  connections: PersonalGrant[];
}

export function usePersonalGrants(
  instance: { id: string; generation?: number; access?: string },
  refreshWhileVisible = false,
  enabled = true,
) {
  const { user } = useAuth();
  const key = [
    "agent-instances",
    user?.id,
    user?.permissions,
    instance.id,
    "my-connections",
    instance.generation,
    instance.access,
  ] as const;
  const query = useQuery({
    queryKey: key,
    enabled: enabled && !!user && hasCeiling(user.permissions, "agents:read"),
    queryFn: ({ signal }) =>
      request<PersonalGrantList>(
        instanceBaseURL(instance.id) + "/my-connections",
        { signal },
      ),
    retry: false,
    refetchOnWindowFocus: "always",
    refetchInterval: refreshWhileVisible ? 30_000 : false,
  });
  return {
    query,
    key,
    rows: query.isError ? [] : (query.data?.connections ?? []),
  };
}
export function changePersonalGrant(
  instance: string,
  service: string,
  granted: boolean,
  signal: AbortSignal,
) {
  return request<void>(
    instanceBaseURL(instance) +
      "/my-connections/" +
      encodeURIComponent(service),
    { method: granted ? "PUT" : "DELETE", signal },
  );
}

/** For an account that is switched on; it never switches one on. */
export function choosePersonalGrant(
  instance: string,
  service: string,
  choice: ServiceChoice,
  signal: AbortSignal,
) {
  return write<void>(
    instanceBaseURL(instance) +
      "/my-connections/" +
      encodeURIComponent(service) +
      "/choice",
    "PUT",
    { choice },
    signal,
  );
}
