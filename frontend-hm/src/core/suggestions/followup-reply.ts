import type { Message } from "@langchain/langgraph-sdk";

import { canQuoteForModel } from "@/core/messages/model-failure";
import { getMessageRunId, getTurnOutcome } from "@/core/messages/run-duration";
import {
  extractTextFromMessage,
  hasFinalAgentAnswer,
  isHiddenFromUIMessage,
  isUploadPlaceholderMessage,
  stripUploadedFilesTag,
} from "@/core/messages/utils";
import type { ReplyIssue } from "@/core/threads/types";

const isShown = (message: Message) =>
  !isHiddenFromUIMessage(message) && !isUploadPlaceholderMessage(message);

const isQuestion = (message: Message) =>
  message.type === "human" && isShown(message);

function lastIndex(
  messages: readonly Message[],
  matches: (message: Message) => boolean,
) {
  let index = messages.length - 1;
  while (index >= 0 && !matches(messages[index]!)) index--;
  return index;
}

const questionText = (message: Message) =>
  stripUploadedFilesTag(extractTextFromMessage(message));

/**
 * Until the server names a sent message, the page can keep its own copy of it
 * behind the reply. Only a copy of the question just answered is dropped, so a
 * new question still ends the turn before it.
 */
function withoutLocalCopy(messages: readonly Message[]) {
  const reply = lastIndex(messages, (message) => message.type === "ai");
  const asked = messages[lastIndex(messages.slice(0, reply + 1), isQuestion)];
  const isCopy = (message: Message) =>
    asked !== undefined &&
    message.type === "human" &&
    (!message.id || message.id.startsWith("opt-")) &&
    questionText(message) === questionText(asked);
  return messages.slice(reply + 1).every((m) => !isShown(m) || isCopy(m))
    ? messages.slice(0, reply + 1)
    : messages;
}

/**
 * The reply that follow-up suggestions may build on: the finished answer that
 * ends the latest turn, never one of an earlier turn.
 *
 * `null` means that turn was stopped, interrupted or failed, so it never gets
 * any. `undefined` means there is no finished answer yet: messages, run
 * outcomes and a reconnecting reply can settle after the run does.
 */
export function followupReplyId(
  shownMessages: readonly Message[],
  replyIssues: readonly ReplyIssue[] = [],
): string | null | undefined {
  const messages = withoutLocalCopy(shownMessages);
  const asked = lastIndex(messages, isQuestion);
  const turn = messages.slice(asked + 1);
  const reply = turn.filter(isShown).at(-1);
  if (!reply) return undefined;
  if (!canQuoteForModel(reply)) return null;

  const runId = getMessageRunId(reply);
  const outcomes = turn
    .filter((message) => getMessageRunId(message) === runId)
    .map((message) => getTurnOutcome(message.additional_kwargs?.turn_outcome));
  const askedId = messages[asked]?.id;
  // A live reply may not name its run yet; the message it answers does.
  const issues = replyIssues.filter((issue) =>
    runId
      ? issue.runId === runId
      : askedId !== undefined && issue.anchorId === askedId,
  );
  if (
    outcomes.some(
      (outcome) => outcome === "stopped" || outcome === "interrupted",
    ) ||
    issues.some((issue) => issue.kind !== "reconnecting")
  )
    return null;
  if (issues.length > 0 || outcomes.includes("running")) return undefined;
  return hasFinalAgentAnswer(messages) ? reply.id : undefined;
}
