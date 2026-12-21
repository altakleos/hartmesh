/**
 * Server-side failures carry a typed kind plus English text. This page uses
 * just the kind and model name, choosing localized words from them; it never
 * displays or parses that English.
 */
import type { Message } from "@langchain/langgraph-sdk";

import type { ChatModelsTranslations } from "@/core/i18n/locales/chat-models-en";
import { textOfMessage } from "@/core/threads/utils";

export type ModelFailure =
  | { kind: "not_accepted"; model: string }
  | { kind: "unanswered" };

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function readModelFailure(kwargs: unknown): ModelFailure | null {
  if (!record(kwargs) || kwargs.error_type !== "model_failure") return null;
  const model =
    typeof kwargs.error_model === "string" ? kwargs.error_model.trim() : "";
  if (kwargs.error_reason === "rejected_request" && model)
    return { kind: "not_accepted", model };
  // Every other class, a class added later, and a rejection without a name.
  return { kind: "unanswered" };
}

export function modelFailureSentence(
  failure: ModelFailure,
  copy: ChatModelsTranslations,
): string {
  return failure.kind === "not_accepted"
    ? copy.notAccepted(failure.model)
    : copy.unanswered;
}

/** Localized words for an assistant reply typed as a model failure, else null. */
export function modelFailureText(
  message: Message,
  copy: ChatModelsTranslations,
): string | null {
  if (message.type !== "ai") return null;
  const failure = readModelFailure(message.additional_kwargs);
  return failure ? modelFailureSentence(failure, copy) : null;
}

/** What a reader is given for a message outside the chat view: copies, notices. */
export function readerTextOfMessage(
  message: Message,
  copy: ChatModelsTranslations,
): string | null {
  return modelFailureText(message, copy) ?? textOfMessage(message);
}
