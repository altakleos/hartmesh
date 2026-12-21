import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import {
  modelFailureText,
  readerTextOfMessage,
} from "@/core/messages/model-failure";

const failed = {
  type: "ai",
  id: "ai-1",
  content: "English the server stored.",
  additional_kwargs: {
    error_type: "model_failure",
    error_reason: "rejected_request",
    error_model: "Usual model",
  },
} as Message;

const ordinary = {
  type: "ai",
  id: "ai-2",
  content: "Here is the quote.",
} as Message;

describe("text a reader gets for a message", () => {
  test("a typed failure gives its localized words", () => {
    expect(modelFailureText(failed, enUS.chatModels)).toBe(
      enUS.chatModels.notAccepted("Usual model"),
    );
    expect(readerTextOfMessage(failed, zhCN.chatModels)).toBe(
      zhCN.chatModels.notAccepted("Usual model"),
    );
  });

  test("the stored English never comes back", () => {
    expect(readerTextOfMessage(failed, enUS.chatModels)).not.toContain(
      "English the server stored",
    );
  });

  test("an ordinary answer keeps its own text", () => {
    expect(modelFailureText(ordinary, enUS.chatModels)).toBeNull();
    expect(readerTextOfMessage(ordinary, enUS.chatModels)).toBe(
      "Here is the quote.",
    );
  });

  test("a person's message is never read as a failure", () => {
    const human = { ...failed, type: "human" } as Message;
    expect(modelFailureText(human, enUS.chatModels)).toBeNull();
  });
});
