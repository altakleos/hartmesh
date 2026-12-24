import type { Message } from "@langchain/langgraph-sdk";

import type { HumanInputRequest, HumanInputResponse } from "./human-input";
import { getToolCallIds, readToolCallList } from "./tool-calls";

/**
 * The tool message identifies an MCP form elicitation. Never read the
 * question or derive its options from the contents of a message.
 */
export const SERVICE_QUESTION_SOURCE = "service_question";

export interface ServiceQuestionCard {
  request_id: string;
  vendor: string;
  service_id: string | null;
  scope: string;
}

/** The kind the Gateway read from a choice's value; never derived here. */
export type ServiceChoiceKind = "once" | "always" | "decline" | "other";

export interface ServiceChoice {
  value: string;
  label: string;
  kind: ServiceChoiceKind;
}

/**
 * A reader other than the requester gets a reduced view without the form.
 */
export interface ServiceQuestionView {
  state:
    | "open"
    | "sending"
    | "answered"
    | "expired"
    | "not_done"
    | "not_answered"
    | "held_back"
    | "unknown"
    | "waiting"
    | "ended";
  request_id?: string;
  vendor: string;
  service_id?: string | null;
  scope?: string;
  round?: number;
  administrator?: boolean;
  outcome?: { kind: ServiceChoiceKind; label: string } | null;
  title?: string;
  message?: string;
  choices?: ServiceChoice[];
  withheld?: number;
  waiting_for?: string | null;
  /**
   * A choice ended the question: this synth's, or without one the company's.
   * Also given with every `unknown` one about the person's own account.
   */
  held_back?: { synth: string | null; choice: { en: string; zh: string } };
  /** The question is open again after an answer that may have reached the service. */
  answer_lost?: boolean;
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function readServiceQuestionCard(
  message: Message,
): ServiceQuestionCard | null {
  if (message.type !== "tool") return null;
  const card = record(record(Reflect.get(message, "artifact"))?.human_input);
  if (
    card?.source !== SERVICE_QUESTION_SOURCE ||
    card.kind !== "human_input_request" ||
    typeof card.request_id !== "string" ||
    !card.request_id ||
    typeof card.vendor !== "string" ||
    (card.service_id != null && typeof card.service_id !== "string")
  )
    return null;
  return {
    request_id: card.request_id,
    vendor: card.vendor,
    service_id: card.service_id ?? null,
    scope: typeof card.scope === "string" ? card.scope : "address",
  };
}

/**
 * The messages of answers that could not be sent: the result marked
 * `service_question_attempt` and the call that asked for it. Neither is an
 * answer, so the feed shows neither.
 */
export function unsentAnswerMessages(messages: readonly Message[]) {
  const calls = new Set<string>();
  const left = new Set<Message>();
  for (const message of messages) {
    if (
      message.type === "tool" &&
      record(Reflect.get(message, "artifact"))?.service_question_attempt
    ) {
      calls.add(message.tool_call_id);
      left.add(message);
    }
  }
  if (calls.size === 0) return left;
  for (const message of messages) {
    if (message.type !== "ai") continue;
    const ids = getToolCallIds(message.tool_calls);
    if (
      ids.length > 0 &&
      ids.length === readToolCallList(message.tool_calls)?.length &&
      ids.every((id) => calls.has(id))
    )
      left.add(message);
  }
  return left;
}

const ALLOWING = new Set<ServiceChoiceKind>(["once", "always"]);

/**
 * Promote one allow and one decline. Keep the order of all other options,
 * with no disclosure needed when neither kind exists.
 */
export function arrangeChoices(choices: readonly ServiceChoice[]) {
  const allow = choices.find((choice) => ALLOWING.has(choice.kind));
  const decline = choices.find((choice) => choice.kind === "decline");
  if (!allow && !decline) return { front: [...choices], more: [] };
  const front = [allow, decline].filter((choice) => choice !== undefined);
  return {
    front,
    more: choices.filter((choice) => !front.includes(choice)),
  };
}

/**
 * The hidden reply for a pressed choice: its own value, the declining one
 * included. The Gateway replaces the message's text; the text sent here
 * already names neither the value nor the label.
 */
export function serviceQuestionAnswer(
  card: ServiceQuestionCard,
  choice: ServiceChoice,
): { request: HumanInputRequest; response: HumanInputResponse } {
  return {
    request: {
      source: SERVICE_QUESTION_SOURCE,
      version: 1,
      kind: "human_input_request",
      request_id: card.request_id,
      question: "",
      input_mode: "single_choice",
    },
    response: {
      source: SERVICE_QUESTION_SOURCE,
      version: 1,
      kind: "human_input_response",
      request_id: card.request_id,
      response_kind: "option",
      option_id: choice.value,
      value: choice.value,
    },
  };
}
