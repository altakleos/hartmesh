import { getBackendBaseURL } from "@/core/config";
import type { Localized } from "@/core/connections/types";
import type { ExecutionReason } from "@/core/features/api";

import { instanceBaseURL, request, write } from "./api";

/** Fixed when the synth is created. Never derived from how many people it is shared with. */
export type Sharing = "private" | "shared";

export interface SynthView {
  id: string;
  name: string;
  status: "provisioning" | "active" | "suspended" | "deleted";
  generation: number;
  home_id: string | null;
  definition_revision: string;
  creator_id: string;
  /** Null while the synth has no owner. */
  owner_id: string | null;
  sharing: Sharing;
  access: "owner" | "shared";
  shared_count: number;
  memory_enabled: boolean;
  ownerless_since: string | null;
  working: boolean;
  shared_by: string | null;
  shared_at: string | null;
  owner_since: string | null;
  owner_set_by: string | null;
  owner_set_how:
    | "created"
    | "upgrade"
    | "returned"
    | "hand-over"
    | "assigned"
    | "changed"
    | null;
  is_new: boolean;
  before_upgrade: boolean;
}

/** All null for a task that the reader cannot open. */
export interface RunningAssignment {
  work_id: string | null;
  objective: string | null;
  requester_id: string | null;
  started_at: string | null;
}

export interface SynthDetail extends SynthView {
  home_generation?: number | null;
  activity: {
    assignments: RunningAssignment[];
    last_active_at: string | null;
    open_conversations: number;
  };
  home: {
    /** `moving`: the files from before the upgrade are still being moved. */
    state: "available" | "busy" | "unverified" | "moving";
    workspace: "running" | "starting" | "absent";
    files_full?: boolean;
  } | null;
  execution: {
    execution: "ready" | "unavailable";
    reason: ExecutionReason | null;
  };
  /** What its work is best done with. Only its owner receives this. */
  job?: {
    needs: SynthNeed[];
    first: Localized | null;
    /** The first conversation; the card of what the job needs is there. */
    conversation: string | null;
    /** What was given for the files the job asks for, counted from 0. */
    given: Record<string, string>;
    hidden: boolean;
  } | null;
}

export type SynthNeed =
  | { file: Localized; for: "message" | "library" }
  /** The two sentences come with a job of the list; a described synth has none. */
  | { service: string; with?: Localized; without?: Localized }
  | { time: string };

/** Something a new synth may be made for, from this installation's list. */
export interface SynthJob {
  id: string;
  /** Sent back with the creation, so that nobody gets another job than the one they read. */
  digest: string;
  icon: string | null;
  title: Localized;
  text: Localized;
  name: Localized;
  instructions: Localized;
  needs: SynthNeed[];
  first: Localized | null;
}

/** A need that a description brings, in its one language. */
export type OwnNeed =
  | { file: string; for: "message" | "library" }
  | { service: string }
  | { time: string };

export interface WrittenInstructions {
  kind: "written";
  name: string;
  instructions: string;
  needs: OwnNeed[];
}

export type OwnWordsAnswer =
  | WrittenInstructions
  | { kind: "question" | "cannot"; text: string };

/** Whether instructions can be written from a person's own words here. */
export type OwnWordsState =
  | { state: "ready"; longest: number }
  | { state: "off" | "no-model" | "not-allowed" };

export interface SynthCounts {
  allowed: number;
  in_use: number;
  per_user: number;
  mine: number;
}

export interface UnfinishedSynth {
  id: string;
  name: string;
  created_at: string;
}

export interface SynthList {
  instances: SynthView[];
  synths: SynthCounts;
  unfinished: UnfinishedSynth[];
  loaded_at: string;
}

export interface CreateSynth {
  creation_id: string;
  name: string;
  sharing: Sharing;
  brief: string;
  settings?: Record<string, unknown>;
  /** The job it begins with, as it was read. */
  job?: Pick<SynthJob, "id" | "digest">;
  /** Those of a description. A job brings its own. */
  needs?: OwnNeed[];
  /** The person's private synth this is a shared copy of. */
  copy_of?: string;
}

export interface SynthDefinition {
  revision: string;
  brief: string;
  settings: Record<string, unknown>;
}

export function isOwner(synth: Pick<SynthView, "access">) {
  return synth.access === "owner";
}

export const SYNTH_PAGE = 100;

export function listSynths(
  filter: "mine" | "shared" | null,
  offset = 0,
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({
    limit: String(SYNTH_PAGE),
    offset: String(offset),
  });
  if (filter) query.set("filter", filter);
  return request<SynthList>(`${instanceBaseURL()}?${query}`, { signal });
}

export function getSynth(id: string, signal?: AbortSignal) {
  return request<SynthDetail>(instanceBaseURL(id), { signal });
}

/** What a synth may begin with here. Answered only where creating begins with a job. */
export function listSynthJobs(signal?: AbortSignal) {
  return request<{ jobs: SynthJob[]; own_words?: OwnWordsState }>(
    `${instanceBaseURL()}/roles`,
    { signal },
  );
}

/** Longer than the server takes at most, so that its own answer arrives. */
const WRITING_LIMIT = 60_000;

/** `asked`: the last answer was a question, so this one is none. */
export function writeInstructions(
  body: { text: string; asked: boolean },
  signal?: AbortSignal,
) {
  return write<OwnWordsAnswer>(
    `${instanceBaseURL()}/instructions`,
    "POST",
    body,
    signal,
    WRITING_LIMIT,
  );
}

export function createSynth(body: CreateSynth, signal?: AbortSignal) {
  return write<SynthView>(instanceBaseURL(), "POST", body, signal);
}

export function getSynthDefinition(id: string, signal?: AbortSignal) {
  return request<SynthDefinition>(`${instanceBaseURL(id)}/definition`, {
    signal,
  });
}

export function handOver(
  id: string,
  body: { operation_id: string; owner_id: string },
  signal?: AbortSignal,
) {
  return write<SynthView>(`${instanceBaseURL(id)}/owner`, "POST", body, signal);
}

export interface SynthNotices {
  new_for_me: number;
  /** Null for everyone who may not assign owners. */
  ownerless: number | null;
}

export function getNotices(signal?: AbortSignal) {
  return request<SynthNotices>(`${instanceBaseURL()}/notices`, { signal });
}

/** Marks what was recorded by the time the shown list was read, and nothing later. */
export function markNoticesSeen(loadedAt: string, signal?: AbortSignal) {
  return write<void>(
    `${instanceBaseURL()}/notices/seen`,
    "POST",
    { loaded_at: loadedAt },
    signal,
  );
}

// Sharing -------------------------------------------------------------------

export interface SynthPeople {
  owner_id: string | null;
  people: { user_id: string }[];
}

export function getSharing(id: string, signal?: AbortSignal) {
  return request<SynthPeople>(`${instanceBaseURL(id)}/sharing`, { signal });
}

export function removeFromSharing(
  id: string,
  userId: string,
  signal?: AbortSignal,
) {
  return request<{ outcome: "done" | "unchanged" }>(
    `${instanceBaseURL(id)}/sharing/${encodeURIComponent(userId)}`,
    { method: "DELETE", signal },
  );
}

export const MAX_SHARED_SYNTHS = 100;
export const MAX_SHARED_PEOPLE = 50;

export interface ShareChange {
  instance_ids: string[];
  add: string[];
  remove: string[];
}

export interface SharePersonResult {
  user_id: string;
  change: "add" | "remove";
  outcome: "done" | "unchanged" | "refused";
  reason?: string;
}

export interface ShareResult {
  instance_id: string;
  outcome: "done" | "unchanged" | "refused";
  reason?: string;
  people?: SharePersonResult[];
}

export function changeSharing(body: ShareChange, signal?: AbortSignal) {
  return write<{ results: ShareResult[] }>(
    `${instanceBaseURL()}/sharing`,
    "POST",
    body,
    signal,
  );
}

// The administrator ---------------------------------------------------------

export interface OwnerlessSynth {
  id: string;
  name: string;
  status: "active" | "suspended";
  shared_count: number;
  previous_owner_id: string | null;
  ownerless_since: string | null;
  ownerless_reason: "account-off" | "seat-released" | null;
}

export interface CompanySynths {
  ownerless: OwnerlessSynth[];
  shared: { id: string; name: string; owner_id: string }[];
  counts: {
    allowed: number;
    in_use: number;
    ownerless: number;
    per_user: number;
    people: { user_id: string; owned: number; account_off: boolean }[];
  };
}

export function getCompanySynths(offset = 0, signal?: AbortSignal) {
  return request<CompanySynths>(
    `${instanceBaseURL()}/company?limit=100&offset=${offset}`,
    { signal },
  );
}

export interface AssignOwners {
  operation_id: string;
  instance_ids: string[];
  owner_id: string;
}

export interface AssignResult {
  instance_id: string;
  outcome: "done" | "refused";
  reason?: string;
}

export function assignOwners(body: AssignOwners, signal?: AbortSignal) {
  return write<{ results: AssignResult[] }>(
    `${instanceBaseURL()}/company/owner`,
    "POST",
    body,
    signal,
  );
}

// Conversations -------------------------------------------------------------

export interface SynthConversation {
  thread_id: string;
  requester_id: string;
  title: string | null;
  updated_at: string;
  running: boolean;
  /** Current participants; `participant_ids` names at most three of them. */
  participant_count: number;
  participant_ids: string[];
}

export const CONVERSATION_PAGE = 50;

export function listSynthConversations(
  id: string,
  offset = 0,
  signal?: AbortSignal,
) {
  return request<{ conversations: SynthConversation[] }>(
    `${instanceBaseURL(id)}/conversations?limit=${CONVERSATION_PAGE}&offset=${offset}`,
    { signal },
  );
}

export type ConversationKind = "conversation" | "telegram" | "assignment";

export interface Participant {
  user_id: string;
  added_by: string | null;
  added_at: string;
}

export interface Participants {
  participants: Participant[];
  kind: ConversationKind;
  requester_id: string;
}

function conversationURL(id: string, threadId: string) {
  return `${instanceBaseURL(id)}/conversations/${encodeURIComponent(threadId)}`;
}

export function getParticipants(
  id: string,
  threadId: string,
  signal?: AbortSignal,
) {
  return request<Participants>(
    `${conversationURL(id, threadId)}/participants`,
    { signal },
  );
}

export function addParticipant(
  id: string,
  threadId: string,
  userId: string,
  signal?: AbortSignal,
) {
  return write<Participant>(
    `${conversationURL(id, threadId)}/participants`,
    "POST",
    { user_id: userId },
    signal,
  );
}

export function leaveConversation(
  id: string,
  threadId: string,
  signal?: AbortSignal,
) {
  return write<void>(
    `${conversationURL(id, threadId)}/participants/leave`,
    "POST",
    {},
    signal,
  );
}

/** Deletes the thread of the person who is alone in it; its folder goes with it. */
export function deleteConversation(threadId: string, signal?: AbortSignal) {
  return request<unknown>(
    `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}`,
    { method: "DELETE", signal },
  );
}

// Memory --------------------------------------------------------------------

export function removeMemoryProfile(id: string, signal?: AbortSignal) {
  return request<void>(`${instanceBaseURL(id)}/memory/profile`, {
    method: "DELETE",
    signal,
  });
}
