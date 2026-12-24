import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import type {
  ConnectionState,
  Localized,
  ServiceMark,
} from "@/core/connections/types";

import { instanceBaseURL, request } from "./api";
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
export function activeConnectionNames(rows: AgentConnection[]) {
  return rows
    .filter((row) => !isManaged(row) || (row.given && row.reason === null))
    .map((row) => row.service_name ?? row.name);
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
) {
  return request<void>(
    instanceBaseURL(instance) + "/connections/" + encodeURIComponent(id),
    { method: give ? "PUT" : "DELETE", signal },
  );
}

/** Whether a synth may also use what the provider's list holds back. */
export type ServiceChoice = "with" | "without";
export type ServiceChoices = Record<
  ServiceChoice,
  { name: Localized; text: Localized }
>;

export interface PersonalGrant extends ServiceMark {
  service_id: string;
  name: string;
  account_label: string | null;
  state: ConnectionState;
  granted: boolean;
  granted_at: string | null;
  /** What was saved, or null where nothing readable is. Absent from a Gateway without choices. */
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
  return request<void>(
    instanceBaseURL(instance) +
      "/my-connections/" +
      encodeURIComponent(service) +
      "/choice",
    { method: "PUT", body: JSON.stringify({ choice }), signal },
  );
}
