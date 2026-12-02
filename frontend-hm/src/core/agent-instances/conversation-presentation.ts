import type { Message } from "@langchain/langgraph-sdk";

import type { AgentThread } from "@/core/threads/types";

import { agentBlock } from "./presentation";
import { isOwner, type ConversationKind, type SynthDetail } from "./synths";

type Binding = NonNullable<AgentThread["agent_instance"]>;
export function conversationIdentity({
  threadId,
  isNew,
  isMock,
  createdHere,
  row,
  rowKnown,
}: {
  threadId: string;
  isNew: boolean;
  isMock: boolean;
  createdHere?: string | null;
  row?: Pick<AgentThread, "agent_instance"> | null;
  rowKnown: boolean;
}) {
  const agent = rowKnown && row ? (row.agent_instance ?? null) : null;
  return {
    agent,
    legacyCapabilities:
      isNew ||
      isMock ||
      createdHere === threadId ||
      (rowKnown && row?.agent_instance === null),
  };
}
export type ConversationDetailStatus =
  | "loading"
  | "ready"
  | "not-found"
  | "forbidden"
  | "error";
export type ConversationSendBlock =
  | "suspended"
  | "changing"
  | "model-off"
  | "withdrawn"
  | "assignment"
  | "files-full"
  | "unavailable"
  | "loading";
export function conversationSendBlock({
  binding,
  detail,
  feature,
  detailStatus,
  pendingLifecycle,
  kind = null,
  left = false,
  filesFull = false,
}: {
  binding: Binding;
  detail: SynthDetail | null;
  feature: {
    known: boolean;
    enabled: boolean;
    execution?: "ready" | "unavailable";
    reason?: Parameters<typeof agentBlock>[1]["reason"];
  };
  detailStatus: ConversationDetailStatus;
  pendingLifecycle: boolean;
  /** Null until the conversation's people were read. */
  kind?: ConversationKind | null;
  /** The person is no longer in the conversation. */
  left?: boolean;
  filesFull?: boolean;
}): ConversationSendBlock | null {
  if (left || detailStatus === "not-found") return "withdrawn";
  const status = detail?.status ?? binding.status;
  if (status === "deleted") return "withdrawn";
  if (kind === "assignment") return "assignment";
  if (status === "suspended")
    return pendingLifecycle && detail && isOwner(detail)
      ? "changing"
      : "suspended";
  if (!feature.known || !feature.enabled) return "model-off";
  if (detailStatus === "loading") return "loading";
  if (detailStatus !== "ready" || !detail) return "unavailable";
  if (
    agentBlock(detail, {
      ...feature,
      execution: feature.execution ?? "ready",
      reason: feature.reason ?? null,
    })
  )
    return "unavailable";
  if (filesFull) return "files-full";
  return null;
}

/**
 * A branch is offered only while the person can send here: so not before the
 * thread is known to be an ordinary chat or a synth's, and with a synth only in
 * a conversation, never on Telegram or in an assignment.
 */
export function conversationBranches(
  binding: AgentThread["agent_instance"],
  kind: ConversationKind | null,
  block: ConversationSendBlock | null,
): boolean {
  return block === null && (!binding || kind === "conversation");
}

/** Anyone in a conversation may stop a reply there; an assignment's work is stopped by who started it and by the owner. */
export function conversationStopAllowed({
  detail,
  kind,
  userId,
  canCancel,
}: {
  detail: SynthDetail | null;
  kind: ConversationKind | null;
  userId: string | undefined;
  canCancel: boolean;
}): boolean {
  if (!canCancel || !detail || !userId) return false;
  return (
    kind !== "assignment" ||
    isOwner(detail) ||
    detail.activity.assignments.some((run) => run.requester_id === userId)
  );
}

function stamp(message: Message, key: string): string | null {
  const value = message.additional_kwargs?.[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** Who sent a message of a synth conversation, from the Gateway's own stamp. */
export function senderOf(
  message: Message,
): { id: string; name: string | null } | null {
  const id = stamp(message, "sender_id");
  return id ? { id, name: stamp(message, "sender_name") } : null;
}

const SEEDED_RUN = "branch-seed-";

/** Whether a message is another person's to change or repeat. */
export function isSomeoneElses(
  message: Message,
  userId: string | undefined,
): boolean {
  const sender = senderOf(message);
  if (sender) return sender.id !== userId;
  // A copied message without a stamp is nobody's to change.
  const run = (message as { run_id?: unknown }).run_id;
  return typeof run === "string" && run.startsWith(SEEDED_RUN);
}
