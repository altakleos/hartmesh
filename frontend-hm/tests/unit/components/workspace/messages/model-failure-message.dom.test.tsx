import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, describe, expect, rs, test } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";
import { useState } from "react";

import { MessageListItem } from "@/components/workspace/messages/message-list-item";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { readModelFailure } from "@/core/messages/model-failure";
import { buildVisibleHistoryMessages } from "@/core/threads/hooks";
import type { RunMessage } from "@/core/threads/types";

// Rendering of the stored text is what the failure sentence replaces; a plain
// stand-in keeps the markdown pipeline out of the assertions.
rs.mock("@/components/workspace/messages/markdown-content", () => ({
  MarkdownContent: ({ content }: { content: string }) => (
    <div data-testid="stored-text">{content}</div>
  ),
}));

afterEach(cleanup);

const STORED = "Stored English that differs from the sentence.";

function failed(kwargs: Record<string, unknown>): Message {
  return {
    id: "ai-failed",
    type: "ai",
    content: STORED,
    additional_kwargs: kwargs,
  } as unknown as Message;
}

function Localized({ message }: { message: Message }) {
  const [locale, setLocale] = useState<"en-US" | "zh-CN">("en-US");
  return (
    <I18nContext.Provider
      value={{
        locale,
        // Stable, as the provider's is: the hook's mount effect calls it.
        setLocale: setLocale as (next: string) => void,
        t: locale === "en-US" ? enUS : zhCN,
      }}
    >
      <button type="button" onClick={() => setLocale("zh-CN")}>
        switch
      </button>
      <MessageListItem message={message} threadId="thread-1" />
    </I18nContext.Provider>
  );
}

describe("model failure message", () => {
  test("a refused request names its model", () => {
    render(
      <Localized
        message={failed({
          error_type: "model_failure",
          error_reason: "rejected_request",
          error_model: "Orchard XL",
        })}
      />,
    );
    expect(
      screen.getByText(
        "Orchard XL did not accept this message. Change it, choose another model, or start a new chat.",
      ),
    ).toBeDefined();
    expect(screen.queryByText(STORED)).toBeNull();
  });

  test("all remaining kinds get the generic wording", () => {
    for (const kwargs of [
      { error_reason: "did_not_answer" },
      { error_reason: "limit_reached" },
      { error_reason: "key_refused" },
      { error_reason: "no_longer_offered", error_model: "Orchard XL" },
      { error_reason: "rejected_request" },
      { error_reason: "a_class_added_later" },
    ]) {
      render(
        <Localized
          message={failed({ error_type: "model_failure", ...kwargs })}
        />,
      );
      expect(
        screen.getByText(
          "No AI model can answer right now. Your message is kept here. Ask an administrator.",
        ),
      ).toBeDefined();
      expect(screen.queryByText(STORED)).toBeNull();
      cleanup();
    }
  });

  test("untyped replies render unchanged", () => {
    render(
      <Localized
        message={failed({
          deerflow_error_fallback: true,
          error_reason: "rejected_request",
          error_model: "Orchard XL",
        })}
      />,
    );
    expect(screen.getByTestId("stored-text").textContent).toBe(STORED);
    expect(readModelFailure({ error_type: "other" })).toBeNull();
    expect(readModelFailure(undefined)).toBeNull();
  });

  test("follows the locale switch", () => {
    render(
      <Localized
        message={failed({
          error_type: "model_failure",
          error_reason: "rejected_request",
          error_model: "Orchard XL",
        })}
      />,
    );
    act(() => screen.getByRole("button", { name: "switch" }).click());
    expect(
      screen.getByText(
        "Orchard XL 没有接受这条消息。请修改消息、选择其他模型，或开始新的对话。",
      ),
    ).toBeDefined();
  });

  test("keeps the failure fields through the history feed", () => {
    const row = {
      run_id: "run-1",
      seq: 4,
      created_at: "2026-12-01T00:00:00Z",
      content: failed({
        error_type: "model_failure",
        error_reason: "rejected_request",
        error_model: "Orchard XL",
      }),
    } as unknown as RunMessage;
    const [message] = buildVisibleHistoryMessages([row], new Set());
    expect(readModelFailure(message?.additional_kwargs)).toEqual({
      kind: "not_accepted",
      model: "Orchard XL",
    });
  });
});
