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
  | "no-longer-offered"
  /** Kept, and nothing uses it: nobody can sign in with the provider's app. */
  | "app-unavailable"
  /** Kept, and nothing uses it: only work accounts are allowed. */
  | "private-not-allowed";
/** Whether an account may also be used for what the provider's list holds back. */
export type ServiceChoice = "with" | "without";
/** The words the service came with, where there is something to choose. */
export type ServiceChoices = Record<
  ServiceChoice,
  { name: Localized; text: Localized }
> & { note?: Localized | null };
export interface Connection {
  state: ConnectionState;
  /** Only the company's: what was saved, or null where nothing readable is. Absent where nothing can be chosen and nothing is held back. */
  choice?: ServiceChoice | null;
  /** How many shared synths a change to "without" takes something from. Absent where nobody counted. */
  losing?: number;
  /** Made with another app than new sign-ins use. Signing in again changes that. */
  other_app?: boolean;
  /** That app is gone, so the connection stops by itself within the hour. */
  app_removed?: boolean;
  state_reason:
    | "app-unavailable"
    | "private-not-allowed"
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
/** The provider's last word on its app: new sign-ins, only those there are, or nothing. */
export type SignInState = "open" | "stopped" | "ended";
/** Whether private accounts may use the provider's app, and how many are connected. */
export interface PrivateAccounts {
  allowed: boolean;
  number: number;
  by: string | null;
  at: string | null;
}
/** What an administrator decides by, where the provider offers its app. */
export interface ProviderApp {
  /** Whose app a new sign-in uses. */
  in_use: "own" | "provider";
  state: SignInState;
  tested: boolean;
  trouble: Localized | null;
  own_app: boolean;
  /** How many connections still work with the company's own app. */
  own_connections: number;
  /** Absent where nobody tells private accounts apart. */
  private_accounts?: PrivateAccounts | null;
}
export interface ClientSetup {
  /** Absent where the provider offers no app. */
  app?: ProviderApp | null;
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
  /** There only where a new sign-in uses the provider's app. */
  sign_in_state?: SignInState;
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
  company:
    | Connection
    | Pick<Connection, "state" | "other_app" | "app_removed" | "choice">
    | null;
  /** Null: nothing to choose. Absent: this installation does not ask yet. */
  choices?: ServiceChoices | null;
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
    /** The private account that was refused, where its name is known. */
    account?: string;
    /** The synth whose card began it, where the person can still use that synth. */
    synth?: { id: string; name: string } | null;
    /** Only from such a card: whether the account was switched on for the synth. */
    switched_on?: boolean;
  } | null;
}
export interface ReconnectCard {
  kind: "reconnect";
  service_id: string;
  service_name: string;
  scope: Scope;
  owner_user_id: string | null;
}
