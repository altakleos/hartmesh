import type { Message } from "@langchain/langgraph-sdk";
import { z } from "zod";

import type { ChatModelsTranslations } from "@/core/i18n/locales/chat-models-en";

const displayName = z
  .string()
  .min(1)
  .refine((name) => Array.from(name).length <= 255);

export const modelLine = z
  .object({
    kind: z.enum([
      "other_model_without_pictures",
      "other_model",
      "no_longer_offered",
    ]),
    asked: displayName,
    answered: displayName,
  })
  .strict();

export type ModelLine = z.infer<typeof modelLine>;

export function caption(line: ModelLine, copy: ChatModelsTranslations) {
  const render =
    line.kind === "no_longer_offered"
      ? copy.discontinued
      : line.kind === "other_model_without_pictures"
        ? copy.noPictures
        : copy.substitution;
  return render(line.asked, line.answered);
}

export function readLine(message: Message) {
  return message.type === "ai" && message.additional_kwargs?.model_line
    ? modelLine.safeParse(message.additional_kwargs.model_line).data
    : undefined;
}

export type ResponseMarks = Map<string, ModelLine | null>;

export function updateMarks(existing: ResponseMarks, event: unknown) {
  const data = event as {
    type: string;
    message_id?: unknown;
    line?: unknown;
    withdrawn?: unknown;
  };
  const next = new Map(existing);
  if (data.type === "llm.withdrawn" && Array.isArray(data.withdrawn)) {
    for (const id of data.withdrawn)
      if (typeof id === "string") next.set(id, null);
  } else if (
    data.type === "llm.stand_in" &&
    typeof data.message_id === "string"
  ) {
    const line = modelLine.safeParse(data.line).data;
    if (line) next.set(data.message_id, line);
  }
  return next;
}

export function applyMarks(
  messages: Message[],
  marks: ResponseMarks | undefined,
) {
  if (!marks?.size) return messages;
  return messages.flatMap((message): Message[] => {
    if (message.type !== "ai" || !message.id) return [message];
    const saved = marks.get(message.id);
    if (saved === null) return [];
    if (!saved || message.additional_kwargs?.model_line === saved)
      return [message];
    return [
      {
        ...message,
        additional_kwargs: { ...message.additional_kwargs, model_line: saved },
      },
    ];
  });
}
