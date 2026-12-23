import type { SignInState } from "@/core/connections/types";

export type ChannelProviderId = "telegram" | "slack" | "discord" | string;

export interface ChannelCredentialField {
  name: string;
  label: string;
  type: string;
  required: boolean;
}

export type ChannelRuntimeConfigValues = Record<string, string>;

export interface ChannelText {
  en: string;
  zh: string;
}

/** One step of an app's set-up, from the pack. Texts may have `**bold**`. */
export interface ChannelGuideStep {
  title: ChannelText;
  text: ChannelText | null;
  link: { label: ChannelText; url: string } | null;
  do: ChannelText[];
  note: ChannelText | null;
  /** `settings` is readable JSON, for when the link opens without it. */
  paste: { label: ChannelText; text: ChannelText; settings: string } | null;
  /** The credential field shown under this step. */
  key: string | null;
}

export interface ChannelGuide {
  intro: ChannelText | null;
  steps: ChannelGuideStep[];
  keys: Record<
    string,
    { begins: string | null; again: ChannelText | null } | undefined
  >;
  /** By refusal reason, such as `bot-token-refused`. */
  refusals: Record<string, ChannelText | undefined>;
  channel: { title: ChannelText; text: ChannelText } | null;
}

/**
 * Why a save was refused. The first four are found before anything is sent to
 * the service; the others are its answer, and also keys of `refusals`.
 */
export type ChannelSetupReason =
  | "keys-missing"
  | "keys-swapped"
  | "key-repeated"
  | "key-wrong"
  | "bot-token-refused"
  | "app-token-refused"
  | "app-token-scope"
  | "no-connection";

/** Two can have the same name: compare `id`, show `name`. */
export interface ChatWorkspace {
  id: string;
  name: string;
}

/** The provider's own app of a chat service, beside one of the company's. */
export interface SharedChatApp {
  /** Whose app runs; null while none is set up. */
  in_use: "own" | "provider" | null;
  /** Where the provider's app stands. This and the next two while it is in use. */
  workspace: ChatWorkspace | null;
  /** The chat service took it out. */
  removed?: boolean;
  /** The keys of the company's own app are still there. */
  kept?: boolean;
  /** Everybody stays connected on the way back to them. Not told: they do not. */
  back_keeps_accounts?: boolean;
  /** The provider's word: open to all, only to who has it, or to nobody. */
  state: SignInState;
  /** Whether the provider has tried it; `unverified` speaks of the own app. */
  tested: boolean;
  /** Whether a company can still set up an app of its own. */
  own_offered: boolean;
}

export interface ChannelProvider {
  provider: ChannelProviderId;
  display_name: string;
  enabled: boolean;
  configured: boolean;
  running?: boolean;
  switched_on?: boolean;
  /** The id of the person who switched it on, where that is known. */
  switched_by?: string;
  switched_at?: string;
  picture_url?: string | null;
  connected_count?: number;
  unverified?: boolean;
  withdrawn?: boolean;
  bot_name?: string | null;
  requires_connection?: boolean;
  proactive_group_notifications?: boolean;
  connectable?: boolean;
  personal_binding_enabled?: boolean;
  proactive_notifications?: boolean;
  unavailable_reason?: string | null;
  /**
   * Administrators only: why it is not running, as a key of `refusals`, or of
   * the provider's app one of the other three.
   */
  reason?: "link-disabled" | "app-ended" | "app-removed" | "line-down" | null;
  auth_mode: string;
  setup_mode?: "credentials" | "wechat_qr";
  connection_status: string;
  credential_fields: ChannelCredentialField[];
  credential_values?: ChannelRuntimeConfigValues;
  /** Administrators only, where the pack has a guide for this app. */
  guide?: ChannelGuide | null;
  /** Opens the bot. Absent while something it needs is not known. */
  open?: string | null;
  find?: ChannelText | null;
  /**
   * Administrators only. Absent unless the provider's app is offered or in use,
   * or is stopped for a company that had chosen it and disconnected. Without it
   * every page is the one for a company's own app.
   */
  shared_app?: SharedChatApp | null;
}

export interface ChannelProvidersResponse {
  enabled: boolean;
  providers: ChannelProvider[];
  /** Some app has no keys yet, and so is missing from a person's list. */
  not_set_up?: boolean;
}

export interface ChannelConnection {
  connected_at?: string | null;
  personal_binding?: boolean;
  id: string;
  provider: ChannelProviderId;
  status: string;
  external_account_id?: string | null;
  external_account_name?: string | null;
  workspace_id?: string | null;
  workspace_name?: string | null;
  scopes: string[];
  metadata: Record<string, unknown>;
}

export interface ChannelConnectionsResponse {
  connections: ChannelConnection[];
}

export interface ChannelConnectResponse {
  provider: ChannelProviderId;
  mode: string;
  url?: string | null;
  code: string;
  attempt_id?: string;
  instruction: string;
  expires_in: number;
}

export interface ChannelConnectStatus {
  connection_id: string | null;
}
