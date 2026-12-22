export type ChannelProviderId = "telegram" | "slack" | "discord" | string;

export interface ChannelCredentialField {
  name: string;
  label: string;
  type: string;
  required: boolean;
}

export type ChannelRuntimeConfigValues = Record<string, string>;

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
  auth_mode: string;
  connection_status: string;
  credential_fields: ChannelCredentialField[];
  credential_values?: ChannelRuntimeConfigValues;
}

export interface ChannelProvidersResponse {
  enabled: boolean;
  providers: ChannelProvider[];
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
