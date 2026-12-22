export type Scope = "personal" | "company";
export type Unavailability =
  | "no-secret"
  | "no-public-host"
  | "no-database"
  | null;
export type Localized = { en: string; zh: string };
export type ConnectionState =
  | "connected"
  | "needs-reconnect"
  | "switched-off"
  | "no-longer-offered";
export interface Connection {
  state: ConnectionState;
  state_reason:
    | "token-refused"
    | "renewal-refused"
    | "key-refused"
    | "client-replaced"
    | "secret-unreadable"
    | "service-moved"
    | null;
  account_label: string | null;
  connected_by: string | null;
  connected_at: string | null;
  method: "sign-in" | "key";
  can_cancel_at_service: boolean;
  agent_count: number | null;
}
export interface ServiceMark {
  picture?: string | null;
  glyph?: string | null;
}
export interface ServiceCategory {
  id: string;
  name: Localized;
}
export interface GuideStep {
  text: Localized;
  return_address: boolean;
  link: string | null;
}
export interface ClientSetup {
  client_key: string;
  client: "registered" | "provided";
  state:
    | "ready"
    | "registers"
    | "registered"
    | "needed"
    | "refused"
    | "unreadable"
    | "service-moved"
    | "address-changed";
  client_id?: string | null;
  set_by: string | null;
  set_at: string | null;
  vendor?: string;
  guide?: { steps: GuideStep[]; note: Localized | null } | null;
  scopes: string[];
}
export interface ServiceView extends ServiceMark {
  service_id: string;
  name: string;
  category: string | null;
  description: Localized | null;
  note?: Localized | null;
  limit_notes?: Record<Scope | "shared_synth", Localized | null>;
  disconnect_note?: Record<Scope, Localized | null>;
  shared?: { vendor: string; services: string[] };
  /** Host and path where the vendor keeps what a person chose to always allow. */
  approvals_address?: string | null;
  status: "on" | "off" | "being-set-up" | "no-longer-offered";
  offered: { personal: "sign-in" | null; company: "sign-in" | "key" | null };
  limited: Record<Scope | "shared_synth", boolean>;
  setup?: ClientSetup | null;
  key_fields?:
    | {
        name: string;
        label: Localized;
        secret: boolean;
        help?: Localized | null;
      }[]
    | null;
  unverified?: boolean;
  /** The company's connection and each person's; for administrators only. */
  connection_count?: number;
  enabled_by?: string | null;
  enabled_at?: string | null;
  personal: Connection | null;
  company: Connection | Pick<Connection, "state"> | null;
}
export interface Connections {
  catalogue?: "ready" | "none" | "unreadable" | null;
  categories?: ServiceCategory[];
  services: ServiceView[];
  administrator: boolean;
  sign_in: boolean;
  reason: Unavailability;
  return_address: string | null;
  returned: {
    service_id: string;
    scope: Scope;
    outcome: string;
    detail: string | null;
  } | null;
}
export interface ReconnectCard {
  kind: "reconnect";
  service_id: string;
  service_name: string;
  scope: Scope;
  owner_user_id: string | null;
}
