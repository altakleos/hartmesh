import type { FeaturesResponse } from "@/core/features/api";
import type { ModelLine } from "@/core/messages/model-line";
import type { ImportReceipt } from "@/core/threads/conversation-file-import";

export type SharingOperation = "read" | "publish" | "continue";
const operations: SharingOperation[] = ["read", "publish", "continue"];
export function sharedConversationOperations(
  features: Pick<FeaturesResponse, "shared_conversations">,
) {
  const available = features.shared_conversations;
  return available?.version === 1 && Array.isArray(available.operations)
    ? operations.filter((op) => available.operations.includes(op))
    : [];
}

export interface SnapshotFile {
  path: string;
  size: number;
  sha256: string;
  also_named?: string[];
}
export interface SharedMember extends SnapshotFile {
  available: boolean;
  publication_id: string | null;
  shared_path: string | null;
}
export interface SnapshotSummary {
  publication_id: string;
  title: string;
  publisher: string | null;
  publisher_id?: string | null;
  published_at: string;
}
export interface RetainedSharedFile {
  path: string;
  publisher_id?: string | null;
}

export type Answerer =
  | {
      kind: "assistant";
      reason?: "no_access" | "paused" | "unavailable";
    }
  | { kind: "agent"; id: string; name: string };
export type ContinueTarget =
  | { kind: "assistant" }
  | { kind: "agent"; id: string };
export function continueTarget(answerer: Answerer): ContinueTarget {
  return answerer.kind === "agent"
    ? { kind: "agent", id: answerer.id }
    : { kind: "assistant" };
}
export function sameTarget(a: ContinueTarget, b: ContinueTarget) {
  return a.kind === "agent"
    ? b.kind === "agent" && a.id === b.id
    : b.kind === "assistant";
}
export function validAnswerer(value: unknown): value is Answerer {
  if (!value || typeof value !== "object" || !("kind" in value)) return false;
  if (value.kind === "assistant")
    return (
      !("reason" in value) ||
      ["no_access", "paused", "unavailable"].some(
        (reason) => reason === value.reason,
      )
    );
  return (
    value.kind === "agent" &&
    "id" in value &&
    typeof value.id === "string" &&
    !!value.id.trim() &&
    "name" in value &&
    typeof value.name === "string" &&
    !!value.name.trim()
  );
}
export interface Snapshot extends SnapshotSummary {
  with: { kind: "employee" | "assistant"; id: string; name: string } | null;
  messages: {
    type: "ai" | "human";
    content: string;
    line?: ModelLine | null;
    failure?: {
      kind: "not_accepted" | "too_long" | "unanswered";
      model?: string | null;
    } | null;
  }[];
  transcript: SharedMember;
  files: SharedMember[];
  can_remove: boolean;
  answerer: Answerer;
}
export interface RetiredSnapshot {
  publisher_id?: string;
  removed: true;
  publisher: string | null;
  published_at: string;
}
export type SnapshotOrigin = NonNullable<Snapshot["with"]>;

export interface OwnSnapshot {
  thread_id: string;
  publication_id: string;
  published_at: string;
  can_remove: boolean;
  current?: boolean | null;
}
export interface OwnSnapshots {
  conversations: OwnSnapshot[];
}

export interface SnapshotDraft {
  title: string;
  snapshot: string;
  message_count: number;
  files: SnapshotFile[];
  already_shared: boolean;
  publication_id: string | null;
  replaces?: Pick<OwnSnapshot, "publication_id" | "published_at">;
}
export interface PublishResult {
  publication_id: string;
  created_publication_ids: string[];
  undo_receipt: string | null;
  already_shared: boolean;
  earlier_copy_kept?: boolean;
  replaced_publication_id?: string;
}
export interface ContinuedReceipt extends ImportReceipt {
  source?: {
    kind: "shared_publication";
    publication_id: string;
    sha256: string;
  };
}
export interface ContinueResult {
  thread_id: string;
  answerer: Answerer;
  files: (
    | { path: string; status: "copied"; attachment: ContinuedReceipt }
    | { path: string; status: "not_copied"; reason: string }
  )[];
}

export function ordinarySharedRows<
  T extends { path: string; snapshot_publication_id?: string | null },
>(rows: readonly T[], recognized: boolean) {
  return recognized ? rows.filter((row) => !row.snapshot_publication_id) : rows;
}
export interface SharedHistory {
  publication_id: string;
  message_ids: string[];
}
type SeedMessage = { id?: string; additional_kwargs?: Record<string, unknown> };
export function readSharedHistory(
  messages: readonly SeedMessage[],
  proof: SharedHistory | null | undefined,
) {
  const copied = new Set<string>();
  if (!proof?.publication_id || !proof.message_ids.length)
    return { copied, last: null };
  const ids = new Set(proof.message_ids);
  for (const message of messages) {
    const mark = message.additional_kwargs?.shared_history;
    if (
      message.id &&
      ids.has(message.id) &&
      mark &&
      typeof mark === "object" &&
      "publication_id" in mark &&
      mark.publication_id === proof.publication_id
    )
      copied.add(message.id);
  }
  const last = proof.message_ids.at(-1)!;
  return { copied, last: copied.has(last) ? last : null };
}
