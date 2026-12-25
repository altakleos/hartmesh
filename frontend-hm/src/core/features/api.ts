import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import { noteGates } from "./gates";

export interface UiStarter {
  id: string;
  title: string;
  prompt: string;
}

export interface WorkspacePresentation {
  /** Whether this person is shown the technical screens. */
  technicalScreens: boolean;
  starters: UiStarter[];
}

const TELEGRAM_REASONS = [
  "off",
  "secret-missing",
  "secret-invalid",
  "host-changed",
  "polled-elsewhere",
  "misconfigured",
] as const;

export type TelegramReason = (typeof TELEGRAM_REASONS)[number];

export interface TelegramFeature {
  /** False: no answer, or an answer this client cannot read. */
  known: boolean;
  enabled: boolean;
  bots: "ready" | "unavailable";
  reason: TelegramReason | null;
  /** The reason exactly as the server sent it, for the reference line. */
  reasonCode: string | null;
  voice: "available" | "unavailable";
  voiceProvider: "openai" | "gemini" | null;
}

export const CLOSED_TELEGRAM: TelegramFeature = {
  known: false,
  enabled: false,
  bots: "unavailable",
  reason: null,
  reasonCode: null,
  voice: "unavailable",
  voiceProvider: null,
};

export function selectConversationReferenceLimit(
  features: Pick<FeaturesResponse, "conversation_references">,
) {
  const capability = features.conversation_references;
  const limit = capability?.max_references;
  return capability?.enabled === true &&
    typeof limit === "number" &&
    Number.isSafeInteger(limit) &&
    limit > 0
    ? limit
    : 0;
}

export interface VoiceInputFeature {
  enabled: boolean;
  max_audio_bytes: number;
  max_duration_seconds: number;
}

export function selectVoiceInput(
  features: FeaturesResponse,
): VoiceInputFeature | null {
  const voice = features.voice_input;
  if (
    voice?.enabled !== true ||
    !Number.isInteger(voice.max_audio_bytes) ||
    voice.max_audio_bytes <= 0 ||
    !Number.isInteger(voice.max_duration_seconds) ||
    voice.max_duration_seconds <= 0
  )
    return null;
  return voice;
}

export interface FeaturesResponse {
  /** Present, and true, only where the new chat's rows are offered. */
  first_page?: boolean;
  channel_pictures?: Record<string, string>;
  scheduled_tasks?: { max_active_tasks_per_user?: number };
  /** Synths do tasks at set times. Left out as long as they are closed. */
  synth_tasks?: unknown;
  voice_input?: VoiceInputFeature;
  connection_sign_in?: {
    enabled: boolean;
    reason: string | null;
    attention: number;
    /** The names behind the number. An older server does not send them. */
    attention_services?: string[];
  };
  conversation_references?: {
    enabled?: unknown;
    max_references?: unknown;
  } | null;
  shared_conversations?: { version: number; operations: string[] } | null;
  file_browser?: {
    versions?: unknown;
    storage_mode?: unknown;
    operations?: Partial<Record<"personal" | "shared" | "agent", string[]>>;
  } | null;
  message_search?: boolean;
  /** Queue/Steer during an active interactive run; true only when the Gateway stores run inputs. */
  run_inputs?: unknown;
  telegram?: {
    enabled?: unknown;
    bots?: unknown;
    reason?: unknown;
    voice?: unknown;
    voice_provider?: unknown;
  } | null;
  storage_spaces?: {
    enabled?: boolean;
    native_attachments?: boolean;
    state?: unknown;
    reason?: unknown;
    own?: unknown;
    user_spaces?: unknown;
  };
  accounts?: { seats?: { allowed?: unknown; in_use?: unknown } };
  agent_instances?: {
    connections?: unknown;
    enabled?: unknown;
    execution?: unknown;
    reason?: unknown;
    synths?: {
      allowed?: unknown;
      in_use?: unknown;
      per_user?: unknown;
      mine?: unknown;
    };
    administrator?: unknown;
  };
  synth_start?: unknown;
  people_search?: unknown;
  customer_administration?: {
    plugin_management?: boolean;
    local_skill_management?: boolean;
    local_mcp_management?: boolean;
    provider_operations?: boolean;
  };
  agents_api: { enabled: boolean };
  browser_control?: { enabled: boolean };
  mcp_tasks?: { enabled: boolean };
  subagent_batches?: {
    enabled?: boolean;
    repository_available?: boolean;
    worker_running?: boolean;
    max_running?: number;
  };
  ui?: {
    about_markdown?: unknown;
    technical_screens?: unknown;
    starters?: { id?: unknown; title?: unknown; prompt?: unknown }[];
  };
  branding?: {
    company_name?: unknown;
    colors?: { primary?: unknown; secondary?: unknown };
    has_logo?: unknown;
    provider?: { display_name?: unknown; support_url?: unknown };
  };
  /** Administrators only: something on the AI models page asks for them. */
  ai_models_attention?: unknown;
  /** Administrators only: Settings lists the people and their accounts. */
  people?: unknown;
  /** Whoever was turned on again has not read yet what works again. */
  returned_work?: unknown;
  /** Whoever signs in with a password, while links for that can be made. */
  password_links?: unknown;
  /** The server keeps each person's model and thinking time for a chat. */
  chat_model_choice?: unknown;
  /** The routes about recipients of messages are available. */
  where_text_goes?: unknown;
}

export function selectWhereTextGoes(features: FeaturesResponse): boolean {
  return features.where_text_goes === true;
}

export function selectChatModelChoice(features: FeaturesResponse): boolean {
  return features.chat_model_choice === true;
}

export function selectReturnedWork(features: FeaturesResponse): boolean {
  return features.returned_work === true;
}

/** Without this answer Settings keeps the form that only adds a person. */
export function selectPeoplePage(features: FeaturesResponse): boolean {
  return features.people === true;
}

/** Null: there is no such part, and nothing about it may be asked. */
export function selectPasswordLinks(
  features: FeaturesResponse,
): { news: boolean } | null {
  const links = features.password_links as { news?: unknown } | null;
  return typeof links === "object" && links
    ? { news: links.news === true }
    : null;
}

export function selectAIModelsAttention(features: FeaturesResponse): boolean {
  return features.ai_models_attention === true;
}

export function selectScheduledTaskLimit(features: FeaturesResponse) {
  const limit = features.scheduled_tasks?.max_active_tasks_per_user;
  return typeof limit === "number" &&
    Number.isInteger(limit) &&
    limit >= 1 &&
    limit <= 100
    ? limit
    : null;
}

/** Optional provider support details supplied by the authenticated Gateway. */
export interface Branding {
  providerName: string | null;
  supportURL: string | null;
}

export interface SubagentBatchesCapability {
  repositoryAvailable: boolean;
  workerRunning: boolean;
  maxRunning: number;
}

export async function fetchFeatures(): Promise<FeaturesResponse> {
  const res = await fetch(`${getBackendBaseURL()}/api/features`);
  if (!res.ok) {
    throw new Error(`Failed to load features: ${res.statusText}`);
  }
  const features = (await res.json()) as FeaturesResponse;
  noteGates(features);
  return features;
}

export async function fetchAgentsApiEnabled(): Promise<boolean> {
  return selectAgentsApiEnabled(await fetchFeatures());
}

export function selectAgentsApiEnabled(features: FeaturesResponse): boolean {
  return features.agents_api.enabled;
}

export function selectRunInputsEnabled(features: FeaturesResponse): boolean {
  return features.run_inputs === true;
}

export function selectSynthTasks(features: FeaturesResponse): boolean {
  return features.synth_tasks === true;
}

export async function fetchBrowserControlEnabled(): Promise<boolean> {
  return selectBrowserControlEnabled(await fetchFeatures());
}

export function selectBrowserControlEnabled(
  features: FeaturesResponse,
): boolean {
  return features.browser_control?.enabled ?? false;
}

export function selectFirstPage(features: FeaturesResponse): boolean {
  return features.first_page === true;
}

/** A null, missing or unreadable key renders nothing about Telegram. */
export function selectTelegram(
  features: FeaturesResponse | undefined,
): TelegramFeature {
  const telegram = features?.telegram;
  if (
    !telegram ||
    typeof telegram.enabled !== "boolean" ||
    (telegram.bots !== "ready" && telegram.bots !== "unavailable")
  ) {
    return CLOSED_TELEGRAM;
  }
  const reasonCode =
    typeof telegram.reason === "string" ? telegram.reason : null;
  return {
    known: true,
    enabled: telegram.enabled,
    bots: telegram.bots,
    reason: TELEGRAM_REASONS.find((reason) => reason === reasonCode) ?? null,
    reasonCode,
    voice: telegram.voice === "available" ? "available" : "unavailable",
    voiceProvider:
      telegram.voice_provider === "openai" ||
      telegram.voice_provider === "gemini"
        ? telegram.voice_provider
        : null,
  };
}

export function selectStorageSpacesEnabled(
  features: FeaturesResponse,
): boolean {
  return features.storage_spaces?.enabled === true;
}

export const STORAGE_REASONS = [
  "disk-too-small",
  "storage-pool-missing",
  "inventory-unreadable",
  "host-unqualified",
  "admission-failed",
] as const;
export type StorageReason = (typeof STORAGE_REASONS)[number];
export type StorageState = "off" | "ready" | "incomplete" | "unavailable";
export type OwnFilesState =
  | "ready"
  | "not-assigned"
  | "no-seat"
  | "unverified"
  | "fault";
export interface StorageFeature {
  known: boolean;
  enabled: boolean;
  state: StorageState;
  reason: StorageReason | null;
  own: OwnFilesState;
  userSpaces: boolean;
}
export interface SeatsFeature {
  allowed: number;
  inUse: number;
}

export const EXECUTION_REASONS = [
  "storage-unavailable",
  "agents-none",
  "operator-hold",
  "host-replaced",
  "space-unverified",
  "space-not-assigned",
] as const;
export type ExecutionReason = (typeof EXECUTION_REASONS)[number];
export interface AgentInstancesFeature {
  /** Company connections reach the runs of synths. */
  connections?: boolean;
  known: boolean;
  enabled: boolean;
  execution: "ready" | "unavailable";
  reason: ExecutionReason | null;
  synths: { allowed: number; inUse: number; perUser: number; mine: number };
  /** The caller may see every shared synth's owner and assign owners. */
  administrator?: boolean;
  /** A synth may be created with what its work needs, or as a shared copy. */
  start?: boolean;
}

function wholeCount(value: unknown): number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : 0;
}

export function selectAgentInstances(
  features: FeaturesResponse | undefined,
): AgentInstancesFeature {
  const agents = features?.agent_instances;
  if (
    !agents ||
    typeof agents.enabled !== "boolean" ||
    (agents.execution !== "ready" && agents.execution !== "unavailable")
  ) {
    return {
      known: false,
      enabled: false,
      execution: "unavailable",
      reason: null,
      synths: { allowed: 0, inUse: 0, perUser: 0, mine: 0 },
    };
  }
  return {
    known: true,
    enabled: agents.enabled,
    ...(agents.enabled && agents.connections === true
      ? { connections: true }
      : {}),
    execution: agents.execution,
    reason: EXECUTION_REASONS.includes(agents.reason as ExecutionReason)
      ? (agents.reason as ExecutionReason)
      : null,
    synths: {
      allowed: wholeCount(agents.synths?.allowed),
      inUse: wholeCount(agents.synths?.in_use),
      perUser: wholeCount(agents.synths?.per_user),
      mine: wholeCount(agents.synths?.mine),
    },
    ...(agents.enabled && agents.administrator === true
      ? { administrator: true }
      : {}),
    ...(agents.enabled && features?.synth_start === true
      ? { start: true }
      : {}),
  };
}

export function selectPeopleSearch(
  features: FeaturesResponse | undefined,
): "name_or_address" | "prefix" | "exact" {
  const mode = features?.people_search;
  return mode === "prefix" || mode === "name_or_address" ? mode : "exact";
}

/** Failed, absent or malformed discovery never grants file availability. */
export function selectStorageState(
  features: FeaturesResponse | undefined,
): StorageFeature {
  const storage = features?.storage_spaces;
  const states: readonly unknown[] = [
    "off",
    "ready",
    "incomplete",
    "unavailable",
  ];
  if (
    !storage ||
    typeof storage.enabled !== "boolean" ||
    !states.includes(storage.state)
  ) {
    return {
      known: false,
      enabled: false,
      state: "unavailable",
      reason: null,
      own: "ready",
      userSpaces: false,
    };
  }
  const own: readonly unknown[] = [
    "ready",
    "not-assigned",
    "no-seat",
    "unverified",
    "fault",
  ];
  return {
    known: true,
    enabled: storage.enabled,
    state: storage.state as StorageState,
    reason: STORAGE_REASONS.includes(storage.reason as StorageReason)
      ? (storage.reason as StorageReason)
      : null,
    own: own.includes(storage.own) ? (storage.own as OwnFilesState) : "ready",
    userSpaces: storage.user_spaces === true,
  };
}

export { selectStorageState as selectStorage };

export function selectSeats(
  features: FeaturesResponse | undefined,
): SeatsFeature | null {
  const storage = selectStorageState(features);
  // The legacy off envelope reports zero counts. Those are not managed seats.
  if (!storage.known || !storage.enabled || storage.state === "off")
    return null;
  const seats = features?.accounts?.seats;
  const whole = (value: unknown): value is number =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
  return whole(seats?.allowed) && whole(seats?.in_use)
    ? { allowed: seats.allowed, inUse: seats.in_use }
    : null;
}

export async function fetchMcpTasksEnabled(): Promise<boolean> {
  return selectMcpTasksEnabled(await fetchFeatures());
}

export function selectMcpTasksEnabled(features: FeaturesResponse): boolean {
  return features.mcp_tasks?.enabled ?? false;
}

export async function fetchSubagentBatchesCapability(): Promise<SubagentBatchesCapability> {
  return selectSubagentBatchesCapability(await fetchFeatures());
}

export function selectSubagentBatchesCapability(
  features: FeaturesResponse,
): SubagentBatchesCapability {
  const feature = features.subagent_batches;
  const legacyEnabled = feature?.enabled ?? false;
  return {
    repositoryAvailable: feature?.repository_available ?? legacyEnabled,
    workerRunning: feature?.worker_running ?? legacyEnabled,
    maxRunning: feature?.max_running ?? 0,
  };
}

export function validateProviderSupportURL(value: unknown): string | null {
  if (
    typeof value !== "string" ||
    Array.from(value).length > 2048 ||
    /[\s\\\p{Cc}\p{Cf}]/u.test(value)
  ) {
    return null;
  }
  try {
    const authority = /^https:\/\/([^/?#]+)/i.exec(value)?.[1];
    if (!authority || /[@%]/.test(authority)) return null;
    const url = new URL(value);
    return url.protocol === "https:" &&
      url.hostname &&
      url.port !== "0" &&
      !url.username &&
      !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
}

export function selectBranding(
  features: FeaturesResponse,
  installed = false,
): Branding {
  const provider = features.branding?.provider;
  const providerName =
    typeof provider?.display_name === "string"
      ? provider.display_name.trim()
      : "";
  return {
    providerName:
      providerName &&
      Array.from(providerName).length <= 80 &&
      !(
        installed
          ? /[\p{Cc}\p{Cs}\u2028-\u202e\u2066-\u2069\u200b\u200e\u200f\ufeff]/u
          : /[\p{Cc}\p{Cf}]/u
      ).test(providerName)
        ? providerName
        : null,
    supportURL: validateProviderSupportURL(provider?.support_url),
  };
}

/** How many starters Home will draw, mirroring the backend's own cap. */
const MAX_STARTERS = 6;

/**
 * What this deployment says the workspace should show. The operator's switch
 * and the person's role are settled on the server; only its yes shows the
 * technical screens.
 */
export async function fetchWorkspacePresentation(): Promise<WorkspacePresentation> {
  return selectWorkspacePresentation(await fetchFeatures());
}

export function selectAboutMarkdown(features: FeaturesResponse): string | null {
  const markdown = features.ui?.about_markdown;
  return typeof markdown === "string" ? markdown : null;
}

export function selectWorkspacePresentation(
  features: FeaturesResponse,
): WorkspacePresentation {
  const ui = features.ui;
  const starters = Array.isArray(ui?.starters) ? ui.starters : [];
  return {
    technicalScreens: ui?.technical_screens === true,
    starters: starters
      .filter(
        (starter): starter is UiStarter =>
          typeof starter?.id === "string" &&
          typeof starter.title === "string" &&
          typeof starter.prompt === "string" &&
          starter.title.trim().length > 0 &&
          starter.prompt.trim().length > 0,
      )
      // The config enforces this too; holding it here as well keeps the grid
      // a grid if the block ever arrives from somewhere that has not.
      .slice(0, MAX_STARTERS),
  };
}

export function selectCustomerAdministration(features: FeaturesResponse) {
  const effective = features.customer_administration;
  return {
    pluginManagement: effective?.plugin_management === true,
    localSkillManagement: effective?.local_skill_management === true,
    localMcpManagement: effective?.local_mcp_management === true,
    providerOperations: effective?.provider_operations === true,
  };
}
