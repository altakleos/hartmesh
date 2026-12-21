import type { Message } from "@langchain/langgraph-sdk";
import { describe, expect, test } from "@rstest/core";

import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import {
  canQuoteForModel,
  modelFailureText,
  readerTextOfMessage,
  resendTarget,
} from "@/core/messages/model-failure";
import { buildParentConversationContext } from "@/core/sidecar/context";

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

describe("an unanswered message", () => {
  const earlier = {
    ...failed,
    additional_kwargs: { error_type: "model_failure" },
  } as Message;
  const latest = { ...earlier, id: "ai-later" } as Message;
  const reply = { ...failed, id: "rejected" };
  const sent = {
    type: "human",
    id: "copy",
    content: "draft",
    additional_kwargs: { resend_of: latest.id },
  } as Message;

  test("another exchange or a rejected message leaves the action in place", () => {
    expect(resendTarget([earlier, latest, ordinary, reply])).toBe(latest.id);
    expect(resendTarget([reply, ordinary])).toBeUndefined();
    const legacy = { deerflow_error_fallback: true };
    expect(
      resendTarget([{ ...ordinary, additional_kwargs: legacy }]),
    ).toBeUndefined();
  });

  test("the persisted copy retires only its notice and never revives an older one", () => {
    expect(resendTarget([earlier, latest, sent])).toBeUndefined();
    expect(resendTarget([earlier, sent])).toBe(earlier.id);
    expect(
      resendTarget([earlier, latest, sent, { ...latest, id: "another" }]),
    ).toBe("another");
  });

  test("saved notices stay out of model-bound excerpts", () => {
    const messages = [failed, earlier, ordinary, sent];
    expect(messages.filter(canQuoteForModel)).toEqual([ordinary, sent]);
    expect(
      buildParentConversationContext(messages).map((item) => item.content),
    ).toEqual([ordinary.content, sent.content]);
  });
});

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
