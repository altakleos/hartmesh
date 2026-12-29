import type { AIMessage, Message } from "@langchain/langgraph-sdk";

import { interruptedReplyEn } from "@/core/i18n/locales/interrupted-reply";
import { interruptedResultText } from "@/core/tasks/presentation";

import { extractAssignmentCard } from "./chat-tools";
import { extractHumanInputRequest } from "./human-input";
import { importedFileReceipt } from "./imported-file";
import { readLine } from "./model-line";
import {
  readServiceQuestionCard,
  unsentAnswerMessages,
} from "./service-question";
import {
  getToolCalls,
  interruptedToolReply,
  isDecodedToolCall,
  isGuardedStreamInterruption,
  readToolCallList,
} from "./tool-calls";
import { isErrorToolMessage } from "./tool-error";

export { isGuardedStreamInterruption };

interface GenericMessageGroup<T = string> {
  type: T;
  id: string | undefined;
  messages: Message[];
}

interface HumanMessageGroup extends GenericMessageGroup<"human"> {}

interface AssistantProcessingGroup extends GenericMessageGroup<"assistant:processing"> {}

interface AssistantMessageGroup extends GenericMessageGroup<"assistant"> {}

interface AssistantPresentFilesGroup extends GenericMessageGroup<"assistant:present-files"> {}

interface AssistantClarificationGroup extends GenericMessageGroup<"assistant:clarification"> {}

interface AssistantSubagentGroup extends GenericMessageGroup<"assistant:subagent"> {}

interface AssistantAssignmentGroup extends GenericMessageGroup<"assistant:assignment-card"> {}

export type MessageGroup =
  | HumanMessageGroup
  | AssistantProcessingGroup
  | GenericMessageGroup<"assistant:imported-file">
  | GenericMessageGroup<"assistant:caption">
  | AssistantMessageGroup
  | AssistantPresentFilesGroup
  | AssistantClarificationGroup
  | AssistantAssignmentGroup
  | GenericMessageGroup<"assistant:service-question">
  | AssistantSubagentGroup;

const HIDDEN_CONTROL_MESSAGE_NAMES = new Set([
  "summary",
  "loop_warning",
  "todo_reminder",
  "todo_completion_reminder",
]);

/**
 * The present-files group a tool result already opened in the current turn,
 * if any: search back to the turn's human message.
 */
function presentedByToolResultGroupOfTurn(
  groups: MessageGroup[],
): MessageGroup | null {
  for (let index = groups.length - 1; index >= 0; index--) {
    const group = groups[index]!;
    if (group.type === "human") return null;
    if (
      group.type === "assistant:present-files" &&
      group.messages[0]?.type === "tool"
    ) {
      return group;
    }
  }
  return null;
}

/** Whether nothing of the model or its tools follows before the next person. */
function endsItsTurn(messages: Message[], index: number) {
  const next = messages
    .slice(index + 1)
    .find((message) => !isHiddenFromUIMessage(message));
  return !next || next.type === "human";
}

export function getMessageGroups(
  messages: Message[],
  { isCurrentTurnLoading = false }: { isCurrentTurnLoading?: boolean } = {},
): MessageGroup[] {
  if (messages.length === 0) {
    return [];
  }

  const groups: MessageGroup[] = [];
  let currentTurnStartIndex = -1;
  if (isCurrentTurnLoading) {
    for (let index = messages.length - 1; index >= 0; index--) {
      const message = messages[index];
      if (message?.type === "human" && !isHiddenFromUIMessage(message)) {
        currentTurnStartIndex = index;
        break;
      }
    }
  }

  // Returns the last group if it can still accept tool messages
  // (i.e. it's an in-flight processing group, not a terminal human/assistant group).
  function lastOpenGroup() {
    // A present-files group a tool result opened shows chips only, so it is
    // skipped: a sibling tool result belongs with its step, above the chips.
    for (let index = groups.length - 1; index >= 0; index--) {
      const group = groups[index]!;
      if (
        (group.type === "assistant:imported-file" ||
          group.type === "assistant:present-files") &&
        group.messages[0]?.type === "tool"
      ) {
        continue;
      }
      if (
        group.type !== "human" &&
        group.type !== "assistant" &&
        group.type !== "assistant:clarification" &&
        group.type !== "assistant:assignment-card" &&
        group.type !== "assistant:service-question"
      ) {
        return group;
      }
      return null;
    }
    return null;
  }

  const unsent = unsentAnswerMessages(messages);
  for (const [messageIndex, message] of messages.entries()) {
    if (isHiddenFromUIMessage(message) || unsent.has(message)) {
      continue;
    }

    if (message.type === "human") {
      groups.push({ id: message.id, type: "human", messages: [message] });
      continue;
    }

    if (message.type === "tool") {
      if (isClarificationToolMessage(message)) {
        // Add to the preceding processing group to preserve tool-call association,
        // then also open a standalone clarification group for prominent display.
        lastOpenGroup()?.messages.push(message);
        groups.push({
          id: message.id,
          type: "assistant:clarification",
          messages: [message],
        });
      } else if (importedFileReceipt(message)) {
        lastOpenGroup()?.messages.push(message);
        groups.push({
          id: message.id,
          type: "assistant:imported-file",
          messages: [message],
        });
      } else if (extractAssignmentCard(message)) {
        lastOpenGroup()?.messages.push(message);
        groups.push({
          id: message.id,
          type: "assistant:assignment-card",
          messages: [message],
        });
      } else if (readServiceQuestionCard(message)) {
        // Its step stays among the steps; the card is its own terminal group.
        lastOpenGroup()?.messages.push(message);
        groups.push({
          id: message.id,
          type: "assistant:service-question",
          messages: [message],
        });
      } else if (hasPresentFiles(message)) {
        // A tool result that presented the files it was asked to make. It keeps
        // its place among the steps, and the files it handed over get the
        // same group a `present_files` call would have made, so the chips and
        // the archive action render whichever way the files arrived. A turn
        // that presents twice (a build, then a revision of its words) joins
        // the second result to the first group: one row of chips, the union
        // of both, rather than the same files listed twice.
        lastOpenGroup()?.messages.push(message);
        const earlier = presentedByToolResultGroupOfTurn(groups);
        if (earlier) {
          earlier.messages.push(message);
        } else {
          groups.push({
            id: message.id,
            type: "assistant:present-files",
            messages: [message],
          });
        }
      } else {
        const open = lastOpenGroup();
        if (open) {
          open.messages.push(message);
        } else {
          // Fallback for orphan tool messages — LangGraph `messages-tuple` can
          // emit tool-result events out of order or replay them from subagent
          // state (e.g. bash subagent under LocalSandboxProvider with
          // allow_host_bash). When that happens, the tool message arrives after
          // a terminal group and lastOpenGroup() returns null. Previously we
          // dropped the message with console.error, silently hiding the tool
          // result from the UI. Attach to the most recent group instead so the
          // user can still see what the agent did.
          const lastGroup = groups[groups.length - 1];
          if (
            lastGroup &&
            lastGroup.type !== "assistant:assignment-card" &&
            lastGroup.type !== "assistant:service-question"
          ) {
            lastGroup.messages.push(message);
          } else {
            // Leading orphan: `groups` is empty when this tool message
            // arrives. Two paths reach here: (1) history pagination cuts by
            // event seq, not turn boundaries, so the first loaded page begins
            // mid-turn with a tool result whose AI tool-call sits on an
            // unloaded older page (#4399); (2) the tool message is preceded
            // only by hidden control messages. Open a processing group so it
            // stays visible instead of being dropped with a per-render console
            // error.
            //
            // Only case (1) self-heals — loading the older page re-groups the
            // tool under its real turn. Case (2), and any truly orphaned tool
            // with no AI antecedent, has no page to load: the group persists
            // and renders as an empty ChainOfThought shell (convertToSteps
            // emits steps only for `type === "ai"`). That empty shell is an
            // accepted degradation — still a net win over dropping the result
            // and firing console.error every render.
            groups.push({
              id: message.id,
              type: "assistant:processing",
              messages: [message],
            });
          }
        }
      }
      continue;
    }

    if (message.type === "ai") {
      // A message with answer content and no tool calls becomes its own
      // assistant bubble below, which already renders the message's
      // reasoning_content inside the bubble's <Reasoning> collapsible. Such a
      // message must NOT also feed the processing group, or the ChainOfThought
      // panel above the bubble paints the identical reasoning a second time
      // (#3868). Intermediate reasoning (no content) and tool-calling steps
      // still belong in the processing group.
      // A content-only message is not necessarily the final answer while its
      // turn is still streaming: providers can append tool-call chunks to the
      // same message later. Keep that unresolved message in the processing
      // group so its visible text does not jump from an assistant bubble into
      // the steps panel when the tool call arrives (#4304).
      const isUnresolvedAssistantText =
        currentTurnStartIndex >= 0 &&
        messageIndex > currentTurnStartIndex &&
        !isGuardedStreamInterruption(message) &&
        hasContent(message) &&
        !hasToolCalls(message);
      const becomesAssistantBubble =
        hasContent(message) &&
        !hasToolCalls(message) &&
        !isUnresolvedAssistantText;

      // A tagged final answer keeps its normal bubble, identity, and turn
      // actions. Its file chips are rendered within that same row.
      if (hasPresentFiles(message, messages) && !becomesAssistantBubble) {
        groups.push({
          id: message.id,
          type: "assistant:present-files",
          messages: [message],
        });
      } else if (hasSubagent(message)) {
        groups.push({
          id: message.id,
          type: "assistant:subagent",
          messages: [message],
        });
      } else if (
        !becomesAssistantBubble &&
        (hasReasoning(message) ||
          hasToolCalls(message) ||
          isUnresolvedAssistantText)
      ) {
        const lastGroup = groups[groups.length - 1];
        // Accumulate consecutive intermediate AI messages into one processing group.
        if (lastGroup?.type !== "assistant:processing") {
          groups.push({
            id: message.id,
            type: "assistant:processing",
            messages: [message],
          });
        } else {
          lastGroup.messages.push(message);
        }
      } else if (becomesAssistantBubble) {
        groups.push({ id: message.id, type: "assistant", messages: [message] });
      } else if (readLine(message)) {
        groups.push({
          id: message.id,
          type: "assistant:caption",
          messages: [message],
        });
      } else if (
        // A synth's reply that only ever thought arrives empty. Once its turn is
        // over it keeps its place, so that it can say how it ended and be tried
        // again. While the turn runs, the working sign stands there.
        message.additional_kwargs?.thinking_hidden === true &&
        (currentTurnStartIndex < 0 || messageIndex < currentTurnStartIndex) &&
        endsItsTurn(messages, messageIndex)
      ) {
        groups.push({ id: message.id, type: "assistant", messages: [message] });
      }
    }
  }

  return groups;
}

export function getBranchableAssistantGroupIds(
  groups: MessageGroup[],
  isCurrentTurnLoading: boolean,
): Set<string> {
  // Hidden messages were already removed by getMessageGroups, matching the
  // backend's branch checkpoint visibility rules. Within each visible human
  // turn, branching is exposed only when the final AI-bearing group is a
  // terminal assistant text group. Processing, present-files, and subagent
  // groups do not render assistant actions.
  const branchableGroupIds = new Set<string>();
  let lastAIGroup: MessageGroup | null = null;

  const completeTurn = () => {
    if (lastAIGroup?.type === "assistant" && lastAIGroup.id) {
      branchableGroupIds.add(lastAIGroup.id);
    }
    lastAIGroup = null;
  };

  for (const group of groups) {
    if (group.type === "human") {
      completeTurn();
      continue;
    }

    if (group.messages.some((message) => message.type === "ai")) {
      lastAIGroup = group;
    }
  }

  if (!isCurrentTurnLoading) {
    completeTurn();
  }

  return branchableGroupIds;
}

export type EditableTurn = {
  humanMessage: Message;
};

function isTerminalAssistantTextMessage(message: Message | undefined): boolean {
  return (
    message?.type === "ai" &&
    Boolean(extractTextFromMessage(message).trim()) &&
    !hasToolCalls(message)
  );
}

export function getLatestEditableTurn(
  groups: MessageGroup[],
  isCurrentTurnLoading: boolean,
): EditableTurn | null {
  if (isCurrentTurnLoading) {
    return null;
  }

  let candidate: EditableTurn | null = null;
  let currentHumanGroup: MessageGroup | null = null;
  let currentTurnGroups: MessageGroup[] = [];
  let lastAIGroup: MessageGroup | null = null;

  const completeTurn = () => {
    if (!currentHumanGroup) {
      currentTurnGroups = [];
      lastAIGroup = null;
      return;
    }

    const humanMessage = currentHumanGroup?.messages.find(
      (message) => message.type === "human" && message.id,
    );
    let assistantMessage: Message | undefined;
    for (let i = (lastAIGroup?.messages.length ?? 0) - 1; i >= 0; i -= 1) {
      const message = lastAIGroup?.messages[i];
      if (message?.type === "ai" && message.id) {
        assistantMessage = message;
        break;
      }
    }

    if (
      currentHumanGroup &&
      lastAIGroup?.type === "assistant" &&
      humanMessage &&
      isTerminalAssistantTextMessage(assistantMessage)
    ) {
      candidate = {
        humanMessage,
      };
    } else {
      candidate = null;
    }

    currentHumanGroup = null;
    currentTurnGroups = [];
    lastAIGroup = null;
  };

  for (const group of groups) {
    if (group.type === "human") {
      completeTurn();
      currentHumanGroup = group;
      currentTurnGroups = [group];
      continue;
    }

    if (currentHumanGroup) {
      currentTurnGroups.push(group);
    }

    if (group.messages.some((message) => message.type === "ai")) {
      lastAIGroup = group;
    }
  }

  completeTurn();
  return candidate;
}

export function groupMessages<T>(
  messages: Message[],
  mapper: (group: MessageGroup) => T,
): T[] {
  return getMessageGroups(messages)
    .map(mapper)
    .filter((result) => result !== undefined && result !== null) as T[];
}

export function getAssistantTurnUsageMessages(groups: MessageGroup[]) {
  const usageMessagesByGroupIndex: Array<Message[] | null> = Array.from(
    { length: groups.length },
    () => null,
  );

  let turnStartIndex: number | null = null;

  for (const [index, group] of groups.entries()) {
    if (group.type === "human") {
      turnStartIndex = null;
      continue;
    }

    turnStartIndex ??= index;

    const nextGroup = groups[index + 1];
    const isTurnEnd = !nextGroup || nextGroup.type === "human";

    if (!isTurnEnd) {
      continue;
    }

    usageMessagesByGroupIndex[index] = groups
      .slice(turnStartIndex, index + 1)
      .flatMap((currentGroup) => currentGroup.messages)
      .filter((message) => message.type === "ai");

    turnStartIndex = null;
  }

  return usageMessagesByGroupIndex;
}

type MessageMetadataLookup = (
  message: Message,
  index: number,
) => { streamMetadata?: Record<string, unknown> } | undefined;

export type StreamMetadataSnapshot = {
  ids: ReadonlyMap<string, Record<string, unknown>>;
  messages: ReadonlyMap<Message, Record<string, unknown>>;
};

export type StreamingMessageLookup = {
  ids: ReadonlySet<string>;
  messages: ReadonlySet<Message>;
};

export function areStreamMetadataSnapshotsEqual(
  left: StreamMetadataSnapshot,
  right: StreamMetadataSnapshot,
) {
  if (
    left.ids.size !== right.ids.size ||
    left.messages.size !== right.messages.size
  ) {
    return false;
  }

  for (const [id, metadata] of left.ids) {
    if (right.ids.get(id) !== metadata) {
      return false;
    }
  }
  for (const [message, metadata] of left.messages) {
    if (right.messages.get(message) !== metadata) {
      return false;
    }
  }
  return true;
}

export function getStreamMetadataSnapshot(
  messages: Message[],
  getMessagesMetadata?: MessageMetadataLookup,
): StreamMetadataSnapshot {
  const metadataById = new Map<string, Record<string, unknown>>();
  const metadataByMessage = new Map<Message, Record<string, unknown>>();

  messages.forEach((message, index) => {
    const streamMetadata = getMessagesMetadata?.(
      message,
      index,
    )?.streamMetadata;
    if (!streamMetadata) {
      return;
    }

    if (typeof message.id === "string" && message.id.length > 0) {
      metadataById.set(message.id, streamMetadata);
    } else {
      metadataByMessage.set(message, streamMetadata);
    }
  });

  return {
    ids: metadataById,
    messages: metadataByMessage,
  };
}

export function getStreamingMessageLookup(
  messages: Message[],
  isStreaming: boolean,
  getMessagesMetadata?: MessageMetadataLookup,
  settledMetadata?: StreamMetadataSnapshot,
): StreamingMessageLookup {
  const streamingMessageIds = new Set<string>();
  const streamingMessages = new Set<Message>();

  if (!isStreaming) {
    return {
      ids: streamingMessageIds,
      messages: streamingMessages,
    };
  }

  messages.forEach((message, index) => {
    const streamMetadata = getMessagesMetadata?.(
      message,
      index,
    )?.streamMetadata;
    if (!streamMetadata) {
      return;
    }

    if (typeof message.id === "string" && message.id.length > 0) {
      // MessageTupleManager retains metadata until the whole stream instance is
      // cleared. A later run therefore exposes the completed turn's metadata
      // again. Only an unchanged metadata object is stale: a new object for the
      // same message id means that message received another stream event.
      if (settledMetadata?.ids.get(message.id) === streamMetadata) {
        return;
      }
      streamingMessageIds.add(message.id);
    } else if (settledMetadata?.messages.get(message) === streamMetadata) {
      return;
    }
    streamingMessages.add(message);
  });

  return {
    ids: streamingMessageIds,
    messages: streamingMessages,
  };
}

export function isAssistantMessageGroupStreaming(
  groupMessages: Message[],
  streamingMessages: StreamingMessageLookup,
) {
  return groupMessages.some((message) => {
    if (message.type !== "ai") {
      return false;
    }

    return (
      (typeof message.id === "string" &&
        message.id.length > 0 &&
        streamingMessages.ids.has(message.id)) ||
      streamingMessages.messages.has(message)
    );
  });
}

export function interruptionNotice(copy: typeof interruptedReplyEn) {
  return [copy.reason, copy.review].join("\n");
}

// `deriveStableMessageGroups` preserves the identity of a settled group's
// `messages` array across streaming chunks, so caching on that array lets the
// message list re-render per chunk without re-running the derivation for
// every settled turn (#5094). For string-content turns the saved work is the
// reverse/filter/map traversal and its allocations — the regex/trim split
// itself is already cached per message by `inlineReasoningCache`; for
// array-content turns `extractContentFromMessage` has no lower-level cache,
// so this also skips its O(bytes) map/join/trim re-run. Settled group arrays
// are treated as immutable everywhere else, so the same reference always
// yields the same result.
const assistantTurnCopyDataCache = new WeakMap<
  Message[],
  {
    text: string;
    copy: typeof interruptedReplyEn;
  }
>();

export function getAssistantTurnCopyData(
  messages: Message[],
  {
    isStreaming = false,
    copy = interruptedReplyEn,
  }: {
    isStreaming?: boolean;
    copy?: typeof interruptedReplyEn;
  } = {},
) {
  if (isStreaming) {
    return null;
  }

  const cached = assistantTurnCopyDataCache.get(messages);
  if (cached?.copy === copy) {
    return cached.text;
  }

  const copyData =
    [...messages]
      .reverse()
      .filter((message) => message.type === "ai")
      .map((message) => {
        // extractContentFromMessage never returns null, so fall back to
        // reasoning on empty text (same rule as getMessageCopyData) —
        // otherwise a reasoning-only turn loses its copy button entirely.
        const content = extractContentFromMessage(message);
        if (isGuardedStreamInterruption(message)) {
          return [interruptionNotice(copy), interruptedResultText(content)]
            .filter(Boolean)
            .join("\n\n");
        }
        return content.length > 0
          ? content
          : (extractReasoningContentFromMessage(message) ?? "");
      })
      .find((content) => content.length > 0) ?? null;
  if (copyData !== null) {
    assistantTurnCopyDataCache.set(messages, {
      text: copyData,
      copy,
    });
  }
  return copyData;
}

function promptBlockText(block: string | { type?: string; text?: unknown }) {
  if (typeof block === "string") return block;
  if (
    block.type == null ||
    block.type === "text" ||
    block.type === "input_text"
  ) {
    return typeof block.text === "string" ? block.text : "";
  }
  return "";
}

export function getMessageEditText(message: Message): string {
  const content = message.content;
  const original = message.additional_kwargs?.original_user_content;
  if (!Array.isArray(content)) {
    return typeof original === "string" ? original : (content ?? "");
  }

  // Mirror the Gateway for checkpoint copies that still carry upload metadata.
  // Journal history already contains the restored blocks and has no marker.
  const preamble = /^<(current_uploads|uploaded_files)>[\s\S]*?<\/\1>\s*/;
  const first = content[0] === undefined ? "" : promptBlockText(content[0]);
  const prompt = content.map(promptBlockText).filter(Boolean).join("\n");
  if (typeof original !== "string") return prompt;

  const allText = (blocks: typeof content) =>
    blocks
      .map((block) =>
        typeof block === "string"
          ? block
          : "text" in block
            ? block.text
            : undefined,
      )
      .filter((text): text is string => typeof text === "string" && text !== "")
      .join("\n");
  if (preamble.exec(first)?.[0] === first && first !== "") {
    const remaining = content.slice(1);
    const caption = remaining.map(promptBlockText).filter(Boolean).join("\n");
    if (original === caption || original === allText(remaining)) return caption;
  }
  return original === allText(content) ? prompt : original;
}

export function getMessageCopyData(message: Message) {
  const content = extractContentFromMessage(message);
  if (message.type === "human") {
    return stripUploadedFilesTag(content);
  }
  if (content.length > 0) {
    return content;
  }
  return extractReasoningContentFromMessage(message) ?? "";
}

export function extractTextFromMessage(message: Message) {
  if (typeof message.content === "string") {
    return (
      splitInlineReasoningFromAIMessage(message)?.content ??
      message.content.trim()
    );
  }
  if (Array.isArray(message.content)) {
    return message.content
      .map((content) =>
        typeof content === "string"
          ? content
          : content.type === "text"
            ? content.text
            : "",
      )
      .join("\n")
      .trim();
  }
  return "";
}

interface InlineReasoningSplit {
  content: string;
  reasoning: string | null;
}

// Reasoning can quote the whole `<think>...</think>` pair in inline code. Its
// closing tag must not release the private text after it.
function endsQuotedPair(text: string, start: number, closing: number) {
  if (text[closing + "</think>".length] !== "`") return false;
  const quote = text.lastIndexOf("`", closing);
  if (quote < start) return false;
  const body = text.slice(quote + 1, closing);
  return /^<think>/i.test(body) && !/[\r\n]/.test(body);
}

function splitInlineReasoning(content: string): InlineReasoningSplit {
  if (!content.includes("<think>")) {
    return { content: content.trim(), reasoning: null };
  }
  const reasoningParts: string[] = [];
  const visible: string[] = [];
  let cursor = 0;
  let thinking = false;
  let quoted = false;

  // A tag right after a backtick is the model talking about the tag inside
  // inline code, and stays. An opener with no closer yet is reasoning in flight,
  // unless the words before it already quote the tag.
  for (const tag of content.matchAll(/<\/?think>/g)) {
    if (thinking) {
      if (tag[0] !== "</think>" || endsQuotedPair(content, cursor, tag.index))
        continue;
      const body = content.slice(cursor, tag.index).trim();
      if (body) reasoningParts.push(body);
    } else {
      if (tag[0] !== "<think>") continue;
      if (content[tag.index - 1] === "`") {
        quoted = true;
        continue;
      }
      visible.push(content.slice(cursor, tag.index));
    }
    thinking = !thinking;
    cursor = tag.index + tag[0].length;
  }
  if (thinking && quoted && !content.includes("</think>", cursor)) {
    visible.push(content.slice(cursor - "<think>".length));
  } else if (thinking) {
    const tail = content.slice(cursor).trim();
    if (tail) reasoningParts.push(tail);
  } else {
    visible.push(content.slice(cursor));
  }
  return {
    content: visible.join("").trim(),
    reasoning: reasoningParts.length > 0 ? reasoningParts.join("\n\n") : null,
  };
}

/** An assistant's words without the reasoning some models write between them. */
export function withoutInlineReasoning(text: string) {
  return text.includes("<think>") ? splitInlineReasoning(text).content : text;
}

// The split is re-derived on every render: `hasContent`, `hasReasoning`,
// `extractContentFromMessage` and `extractReasoningContentFromMessage` all run
// over the whole message list on each stream chunk, so an unmemoized scan costs
// O(total content) per chunk — quadratic across a long run. Cache per message
// object, keyed by the exact content string it was derived from so a message
// whose `content` is reassigned recomputes instead of serving a stale split.
const inlineReasoningCache = new WeakMap<
  object,
  { content: string; split: InlineReasoningSplit }
>();

function splitInlineReasoningFromAIMessage(message: Message) {
  if (message.type !== "ai" || typeof message.content !== "string") {
    return null;
  }
  const content = message.content;
  const cached = inlineReasoningCache.get(message);
  if (cached?.content === content) {
    return cached.split;
  }
  const split = splitInlineReasoning(content);
  inlineReasoningCache.set(message, { content, split });
  return split;
}

export function extractContentFromMessage(message: Message) {
  if (typeof message.content === "string") {
    return (
      splitInlineReasoningFromAIMessage(message)?.content ??
      message.content.trim()
    );
  }
  if (Array.isArray(message.content)) {
    return message.content
      .map((content) => {
        if (typeof content === "string") {
          return content;
        }
        switch (content.type) {
          case "text":
            return content.text;
          case "image_url":
            const imageURL = extractURLFromImageURLContent(content.image_url);
            return `![image](${imageURL})`;
          default:
            return "";
        }
      })
      .join("\n")
      .trim();
  }
  return "";
}

export function extractReasoningContentFromMessage(message: Message) {
  if (message.type !== "ai") {
    return null;
  }
  if (
    message.additional_kwargs &&
    "reasoning_content" in message.additional_kwargs
  ) {
    return message.additional_kwargs.reasoning_content as string | null;
  }
  if (Array.isArray(message.content)) {
    const part = message.content[0];
    if (part && typeof part === "object" && "thinking" in part) {
      return part.thinking as string;
    }
  }
  if (typeof message.content === "string") {
    return splitInlineReasoningFromAIMessage(message)?.reasoning ?? null;
  }
  return null;
}

export function removeReasoningContentFromMessage(message: Message) {
  if (message.type !== "ai" || !message.additional_kwargs) {
    return;
  }
  delete message.additional_kwargs.reasoning_content;
}

export function extractURLFromImageURLContent(
  content:
    | string
    | {
        url: string;
      },
) {
  if (typeof content === "string") {
    return content;
  }
  return content.url;
}

// A specific guard verdict can supersede the raw transport flag. Later
// tool data invalidates an earlier ending, even if its safety audit remains.
// File presentations still require a receipt on every flagged stream.
function hasGuardedCap(message: AIMessage) {
  if (message.response_metadata?.stream_terminal_invalidated === true)
    return false;
  const marker =
    message.additional_kwargs?.model_length_termination ??
    message.additional_kwargs?.safety_termination;
  return (
    typeof marker === "object" &&
    marker !== null &&
    "detector" in marker &&
    typeof marker.detector === "string" &&
    marker.detector.length > 0 &&
    marker.detector !== "stream_truncated_tool_call"
  );
}

export function hasFinalAgentAnswer(messages: readonly Message[]) {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index]!;
    if (isHiddenFromUIMessage(message) || isUploadPlaceholderMessage(message))
      continue;
    return (
      message.type === "ai" &&
      message.additional_kwargs?.turn_outcome !== "interrupted" &&
      (!interruptedToolReply(message) || hasGuardedCap(message)) &&
      hasContent(message) &&
      !hasToolCalls(message)
    );
  }
  return false;
}

export function hasContent(message: Message) {
  if (typeof message.content === "string") {
    return (
      (
        splitInlineReasoningFromAIMessage(message)?.content ??
        message.content.trim()
      ).length > 0
    );
  }
  if (Array.isArray(message.content)) {
    return message.content.length > 0;
  }
  return false;
}

export function hasReasoning(message: Message) {
  if (message.type !== "ai") {
    return false;
  }
  if (typeof message.additional_kwargs?.reasoning_content === "string") {
    return true;
  }
  if (Array.isArray(message.content)) {
    const part = message.content[0];
    // Compatible with the Anthropic gateway
    return (part as unknown as { type: "thinking" })?.type === "thinking";
  }
  if (typeof message.content === "string") {
    return (
      (splitInlineReasoningFromAIMessage(message)?.reasoning ?? null) !== null
    );
  }
  return false;
}

export function hasToolCalls(message: Message) {
  // Steps can hide a call they cannot read, but only a list known to be
  // empty lets the text beside it end the turn.
  return (
    message.type === "ai" && readToolCallList(message.tool_calls)?.length !== 0
  );
}

/**
 * A file presentation reaches the client three ways: the model's own
 * `present_files` call (an AI message); a tool result that presented the
 * files its call was asked to make (`bash` with a `present` argument); or the
 * turn's final assistant message, tagged by the runtime when the turn
 * produced files nobody presented. The last two are
 * the same field — `additional_kwargs.presented_files`
 * (`deerflow.runtime.presented_files`), server-owned and stripped from any
 * client-supplied message — because the tag *is* the presentation, whichever
 * message carries it. All three draw the same file list.
 *
 * A call decoded from saved text only says what was asked for. It counts once
 * `results` holds its answer with the server's tag, and lists that tag.
 */
export function hasPresentFiles(
  message: Message,
  results: readonly Message[] = [],
) {
  if (message.type === "ai") {
    if (presentedFilesTagOf(message).length > 0) return true;
    return (
      !interruptedToolReply(message) &&
      getToolCalls(message).some(
        (toolCall) =>
          toolCall.name === "present_files" &&
          (!isDecodedToolCall(message, toolCall) ||
            presentedFilesOfCall(toolCall.id, results).length > 0),
      )
    );
  }
  return (
    message.type === "tool" && presentedFilesOfToolResult(message).length > 0
  );
}

function presentedFilesTagOf(message: Message): string[] {
  const presented = message.additional_kwargs?.presented_files;
  return Array.isArray(presented)
    ? presented.filter((path): path is string => typeof path === "string")
    : [];
}

function presentedFilesOfCall(
  id: string | undefined,
  results: readonly Message[],
) {
  return results.flatMap((result) =>
    id && result.type === "tool" && result.tool_call_id === id
      ? presentedFilesTagOf(result)
      : [],
  );
}

function presentedFilesOfToolResult(message: Message): string[] {
  // A `present_files` result carries the tag too, but its call (the AI
  // message above it) already draws those files; reading the result as well
  // would list them twice.
  if (message.type !== "tool" || message.name === "present_files") {
    return [];
  }
  return presentedFilesTagOf(message);
}

export function isClarificationToolMessage(message: Message) {
  return (
    message.type === "tool" &&
    (message.name === "ask_clarification" ||
      extractHumanInputRequest(message) !== null)
  );
}

export function extractPresentFilesFromMessage(
  message: Message,
  results: readonly Message[] = [],
) {
  if (message.type === "tool") {
    return presentedFilesOfToolResult(message);
  }
  if (message.type !== "ai" || !hasPresentFiles(message, results)) {
    return [];
  }
  if (interruptedToolReply(message))
    return [...new Set(presentedFilesTagOf(message))];
  const files: string[] = [];
  for (const toolCall of getToolCalls(message)) {
    if (
      toolCall.name === "present_files" &&
      isDecodedToolCall(message, toolCall)
    ) {
      files.push(...presentedFilesOfCall(toolCall.id, results));
    } else if (
      toolCall.name === "present_files" &&
      Array.isArray(toolCall.args?.filepaths) &&
      !results.some(
        (result) =>
          result.type === "tool" &&
          toolCall.id &&
          result.tool_call_id === toolCall.id &&
          (isErrorToolMessage(result) ||
            extractTextFromMessage(result).startsWith("Error:")),
      )
    ) {
      files.push(
        ...toolCall.args.filepaths.filter(
          (path: unknown): path is string =>
            typeof path === "string" && path.trim() !== "",
        ),
      );
    }
  }
  // A runtime-tagged answer carries its files on the message itself rather
  // than in a call. Both are read, and repeats dropped, so a message that
  // somehow carried both lists each file once.
  files.push(...presentedFilesTagOf(message));
  return [...new Set(files)];
}

export function hasSubagent(message: AIMessage) {
  for (const toolCall of getToolCalls(message)) {
    if (toolCall.name === "task") {
      return true;
    }
  }
  return false;
}

export function findToolCallResult(toolCallId: string, messages: Message[]) {
  for (const message of messages) {
    if (message.type === "tool" && message.tool_call_id === toolCallId) {
      const content = extractTextFromMessage(message);
      if (content) {
        return content;
      }
    }
  }
  return undefined;
}

export function isHiddenFromUIMessage(message: Message) {
  if (message.additional_kwargs?.hide_from_ui === true) {
    return true;
  }
  if (
    typeof message.name === "string" &&
    HIDDEN_CONTROL_MESSAGE_NAMES.has(message.name)
  ) {
    return true;
  }
  // Only the human branch consults the text. Extracting it up front made every
  // caller pay a full content scan for every AI message it was about to
  // discard, and this predicate runs over the whole message list on each
  // stream chunk (grouping, dedup, human-input state).
  if (message.type !== "human") {
    return false;
  }
  const content = extractTextFromMessage(message);
  return (
    content.includes("<slash_skill_activation>") &&
    stripUploadedFilesTag(content).length === 0
  );
}

/**
 * The marker on the optimistic AI message an upload turn shows while its
 * files are in flight ("Uploading files…"). The client makes that message;
 * it is never model output and must not be read as the turn's first answer.
 */
export const UPLOAD_PLACEHOLDER_ELEMENT = "task";
/** Client-local ids only; the server never mints one, so it cannot be echoed. */
export const UPLOAD_PLACEHOLDER_ID_PREFIX = "opt-ai-";

export function isUploadPlaceholderMessage(message: Message): boolean {
  return (
    message.type === "ai" &&
    typeof message.id === "string" &&
    message.id.startsWith(UPLOAD_PLACEHOLDER_ID_PREFIX) &&
    message.additional_kwargs?.element === UPLOAD_PLACEHOLDER_ELEMENT
  );
}

/**
 * Represents a file stored in message additional_kwargs.files.
 * Used for optimistic UI (uploading state) and structured file metadata.
 */
export interface FileInMessage {
  filename: string;
  size: number; // bytes
  path?: string; // virtual path, may not be set during upload
  status?: "uploading" | "uploaded";
}

/**
 * Strip backend-injected human context tags from message content.
 * Kept under its historical name because callers use it for uploaded-file
 * display cleanup.
 *
 * Display-only backward compatibility for #4212: ``<uploaded_files>`` is no
 * longer emitted by the backend and is treated as plain content by the
 * memory/sanitization pipelines, but threads persisted before #4174 still
 * carry legacy blocks in their history. This display/export layer keeps
 * stripping it so old threads render cleanly instead of showing raw XML
 * with server-side upload paths.
 *
 * Accepted tradeoff (review): a live user typing the legacy spelling can
 * hide their own message text / fabricate file chips — display-only and
 * self-inflicted, with no backend semantics. Age-gating the legacy
 * spelling is a possible follow-up if this ever matters.
 */
export function stripUploadedFilesTag(content: string): string {
  return content
    .replace(
      /<(current_uploads|uploaded_files|slash_skill_activation)>[\s\S]*?<\/\1>/g,
      "",
    )
    .trim();
}

/**
 * Tag names that backend middlewares wrap around internal payloads before
 * letting them ride along inside LangGraph message ``content``.
 *
 * These markers are *not* user copy — they come from:
 *
 * - ``UploadsMiddleware`` → ``<current_uploads>`` (``<uploaded_files>`` is
 *   the pre-#4174 spelling, still stripped here for display/export only so
 *   legacy history does not leak raw blocks or server paths — see #4212)
 * - ``SkillActivationMiddleware`` → ``<slash_skill_activation>``
 * - ``DynamicContextMiddleware`` → ``<system-reminder>`` (carrying
 *   ``<memory>`` / ``<current_date>`` inside)
 * - ``TodoListMiddleware`` / ``LoopDetectionMiddleware`` style reminders
 *   live in ``hide_from_ui`` HumanMessages, but their inner payload uses
 *   the same tag vocabulary.
 *
 * The primary filter is {@link isHiddenFromUIMessage}. The Gateway's
 * transcript (``backend/app/gateway/transcript.py``) strips the same tags,
 * as defence in depth for any message that — by middleware bug, provider
 * quirk, or merge-conflict regression — slips through without its
 * ``hide_from_ui`` flag set; keep the two lists together.
 */
export const INTERNAL_MARKER_TAGS = [
  "current_uploads",
  "uploaded_files",
  "slash_skill_activation",
  "system-reminder",
  "memory",
  "current_date",
] as const;

// The upload context block renders sizes as human-readable strings
// (uploads_middleware.py::_format_file_entry emits "<n> KB" / "<n> MB",
// mirroring formatBytes). Convert them back to bytes so the parsed
// FileInMessage.size honours its bytes contract and chips re-render at the
// original magnitude instead of e.g. treating "177.6 KB" as 177 bytes.
function parseHumanReadableSize(raw: string): number {
  const match = /([\d.]+)\s*(B|KB|MB|GB|TB)?/i.exec(raw.trim());
  if (!match) return 0;
  const value = parseFloat(match[1] ?? "");
  if (!Number.isFinite(value)) return 0;
  const multipliers: Record<string, number> = {
    B: 1,
    KB: 1024,
    MB: 1024 ** 2,
    GB: 1024 ** 3,
    TB: 1024 ** 4,
  };
  const unit = (match[2] ?? "B").toUpperCase();
  return Math.round(value * (multipliers[unit] ?? 1));
}

export function parseUploadedFiles(content: string): FileInMessage[] {
  // Match the upload context block. <current_uploads> is what
  // UploadsMiddleware emits (#4174); <uploaded_files> is kept for
  // display-only backward compatibility with pre-#4174 history (#4212).
  const uploadedFilesRegex =
    /<(current_uploads|uploaded_files)>([\s\S]*?)<\/\1>/;
  // eslint-disable-next-line @typescript-eslint/prefer-regexp-exec
  const match = content.match(uploadedFilesRegex);

  if (!match) {
    return [];
  }

  const uploadedFilesContent = match[2];

  // Check if it's "No files have been uploaded yet."
  if (uploadedFilesContent?.includes("No files have been uploaded yet.")) {
    return [];
  }

  // Check if the backend reported no new files were uploaded in this message
  if (uploadedFilesContent?.includes("(empty)")) {
    return [];
  }

  // Parse file list
  // Format: - filename (size)\n  Path: /path/to/file
  // The filename itself may contain parentheses (e.g. "photo (1).png"), so
  // the size group is anchored on the trailing "(<number> <unit>)" pair the
  // backend emits instead of stopping the filename at the first "(".
  const fileRegex =
    /- (.+)\s*\(([\d.]+\s*(?:B|KB|MB|GB|TB))\)\s*\n\s*Path:\s*([^\n]+)/gi;
  const files: FileInMessage[] = [];
  let fileMatch;

  while ((fileMatch = fileRegex.exec(uploadedFilesContent ?? "")) !== null) {
    files.push({
      filename: fileMatch[1].trim(),
      size: parseHumanReadableSize(fileMatch[2]),
      path: fileMatch[3].trim(),
    });
  }

  return files;
}
