import type { Translations } from "@/core/i18n/locales/types";

import type {
  Connection,
  ConnectionState,
  Localized,
  ServiceCategory,
  ReconnectCard,
  Scope,
  ServiceChoice,
  ServiceChoices,
  ServiceView,
  Unavailability,
} from "./types";

const canBeConnected = (row: ServiceView) =>
  row.status === "off" || row.status === "being-set-up";

/** Nobody can sign in to it before the company's app is entered in its steps. */
export function needsSetUp(row: ServiceView) {
  return (
    row.offered.company === "sign-in" &&
    row.setup?.client === "provided" &&
    !["ready", "registers", "registered"].includes(row.setup.state)
  );
}

export function serviceGroups(
  services: ServiceView[],
  scope: Scope | "services",
  reason: Unavailability,
  categories: ServiceCategory[] = [],
  locale = "en-US",
  /** The company's list also takes a service that connecting switches on or that still needs its set-up. */
  offToo = false,
) {
  const categoryOrder = new Map(categories.map(({ id }, index) => [id, index]));
  const available = new Map<string, ServiceView[]>();
  const retained = new Map<string, ServiceView[]>();
  for (const row of [...services].sort((a, b) =>
    a.name.localeCompare(b.name, locale),
  )) {
    if (
      scope !== "services" &&
      !row[scope] &&
      (reason === "no-secret" ||
        !(row.status === "on" || (offToo && canBeConnected(row))) ||
        !row.offered[scope])
    )
      continue;
    const key =
      row.category && categoryOrder.has(row.category) ? row.category : "";
    const groups =
      scope === "company" &&
      row.status !== "on" &&
      !(offToo && !row.company && canBeConnected(row))
        ? retained
        : available;
    const group = groups.get(key) ?? [];
    group.push(row);
    groups.set(key, group);
  }
  const rank = (key: string) => categoryOrder.get(key) ?? categories.length;
  return [available, retained].flatMap((groups) =>
    Array.from(groups).sort(([a], [b]) => rank(a) - rank(b)),
  );
}
/** Whether the provider lets anybody sign in now, where its app is used for it. */
export function signInOpen(
  service: Pick<ServiceView, "sign_in_state">,
  method: string | null = "sign-in",
) {
  return method === "key" || (service.sign_in_state ?? "open") === "open";
}
export function canReconnect(
  service: ServiceView,
  connection: Pick<Connection, "state" | "state_reason"> & {
    method?: Connection["method"];
  },
  admin: boolean,
) {
  return (
    connection.state === "needs-reconnect" &&
    signInOpen(service, connection.method) &&
    (admin ||
      (connection.state_reason !== "secret-unreadable" &&
        service.status !== "being-set-up"))
  );
}
/**
 * What signing in again is good for at a connection that is not broken: it
 * moves to the app in use, or a work account takes the private one's place.
 * Null where it would change nothing, or cannot be done now.
 */
export function signInAgain(
  service: ServiceView,
  connection: Connection,
  reason: Unavailability,
): "again" | "workAccount" | null {
  if (reason || service.status !== "on" || !signInOpen(service)) return null;
  const refused = connection.state === "private-not-allowed";
  if (connection.other_app && (refused || connection.state === "connected"))
    return "again";
  return refused ? "workAccount" : null;
}
/** The connection still works, and stops by itself: its app was removed. */
export const stopsSoon = (
  connection: Pick<Connection, "state" | "app_removed">,
) => connection.state === "connected" && !!connection.app_removed;
/** Whose account a person signs in with. */
export const vendorOf = (service: Pick<ServiceView, "name" | "shared">) =>
  service.shared?.vendor ?? service.name;
export function stateText(
  copy: Translations["connections"],
  state: ConnectionState,
) {
  switch (state) {
    case "connected":
      return copy.state.connected;
    case "needs-reconnect":
      return copy.state.needsReconnect;
    case "switched-off":
      return copy.state.switchedOff;
    case "no-longer-offered":
      return copy.state.noLongerOffered;
    default:
      return copy.signIn.state[state];
  }
}
function object(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : null;
}
export interface SuggestedService {
  callId: string;
  serviceId: string;
  serviceName: string;
}

export function suggestedServices(messages: readonly unknown[]) {
  const cards = new Map<string, SuggestedService>();
  for (const raw of messages) {
    const message = object(raw);
    if (
      message?.type !== "tool" ||
      message.name !== "suggest_connection" ||
      typeof message.tool_call_id !== "string"
    )
      continue;
    const value = object(object(message.artifact)?.connection_card);
    if (
      value?.kind === "connect" &&
      typeof value.service_id === "string" &&
      typeof value.service_name === "string"
    ) {
      cards.set(message.tool_call_id, {
        callId: message.tool_call_id,
        serviceId: value.service_id,
        serviceName: value.service_name,
      });
    }
  }
  return cards;
}

export function connectionCards(
  messages: readonly unknown[],
  userID?: string | null,
) {
  const seen = new Map<string, ReconnectCard>();
  for (const raw of messages) {
    const message = object(raw);
    if (message?.type !== "tool") continue;
    const value = object(object(message.artifact)?.connection_card);
    if (
      value?.kind !== "reconnect" ||
      typeof value.service_id !== "string" ||
      typeof value.service_name !== "string"
    )
      continue;
    const scope = value.scope;
    if (scope !== "personal" && scope !== "company") continue;
    if (
      scope === "personal" &&
      (typeof value.owner_user_id !== "string" ||
        (userID !== undefined && value.owner_user_id !== userID))
    )
      continue;
    if (scope === "company" && value.owner_user_id !== null) continue;
    const card: ReconnectCard = {
      kind: "reconnect",
      scope,
      service_id: value.service_id,
      service_name: value.service_name,
      owner_user_id:
        scope === "company" ? null : (value.owner_user_id as string),
    };
    seen.set(
      JSON.stringify([scope, card.service_id, card.owner_user_id]),
      card,
    );
  }
  return Array.from(seen.values());
}
export function signInReturnPath(
  pathname: string,
  search: string,
  settings: boolean,
) {
  const query = new URLSearchParams(search);
  query.delete("connection_return");
  if (settings) query.set("settings", "connections");
  const suffix = query.toString();
  return suffix ? pathname + "?" + suffix : pathname;
}
export function entryText(
  value: Localized | null | undefined,
  language: keyof Localized,
) {
  return value?.[language] ?? value?.en;
}

export function fillEntry(
  template: string,
  args: Record<string, string | number>,
) {
  return template.replace(/\{(\w+)\}/g, (placeholder, key: string) =>
    Object.hasOwn(args, key) ? String(args[key]) : placeholder,
  );
}
export const fill = fillEntry;
/** What a choice is called, where it is known and its service has words for it. */
export const choiceName = (
  words: ServiceChoices | null | undefined,
  choice: ServiceChoice | null | undefined,
  language: keyof Localized,
  values: { service: string; product: string },
) =>
  words && choice
    ? fillEntry(entryText(words[choice].name, language) ?? "", values)
    : undefined;

export function valueIn<T>(
  map: Record<string, T>,
  key: string | null | undefined,
): T | undefined {
  return key && Object.hasOwn(map, key) ? map[key] : undefined;
}
