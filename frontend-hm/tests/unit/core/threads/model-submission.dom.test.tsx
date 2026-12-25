import { expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { createElement, type ReactNode } from "react";

import { submissionCreated } from "@/core/api/submission-lifecycle";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { DEFAULT_LOCAL_SETTINGS } from "@/core/settings/local";

const sdk = rs.hoisted(() => ({
  submit: rs.fn(async (_input: unknown, _options: unknown) => undefined),
  /** How the next message is refused before it becomes a run. */
  refuse: null as "throws" | "reports" | null,
  options: null as {
    onCreated?: (meta: { thread_id: string; run_id: string }) => void;
    onError?: (error: unknown) => void;
  } | null,
}));
rs.mock("@langchain/langgraph-sdk/react", () => ({
  useStream: (options: NonNullable<typeof sdk.options>) => ({
    isLoading: false,
    messages: [],
    values: {},
    submit: async (input: unknown, submitOptions: unknown) => {
      sdk.options = options;
      if (sdk.refuse === "throws") throw new Error("Refused");
      if (sdk.refuse === "reports") return options.onError?.(new Error("No"));
      const meta = { thread_id: "model-refresh", run_id: "model-run" };
      submissionCreated((submitOptions as { metadata: object }).metadata, meta);
      options.onCreated?.(meta);
      return sdk.submit(input, submitOptions);
    },
    stop: () => undefined,
  }),
}));

test("sends the composer's resolved model and mode even before stored selection updates", async () => {
  const { useThreadStream } = await import("@/core/threads/hooks");
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(
      QueryClientProvider,
      { client },
      createElement(
        I18nContext.Provider,
        { value: { locale: "en-US", setLocale: () => undefined, t: enUS } },
        children,
      ),
    );
  const { result, unmount } = renderHook(
    () =>
      useThreadStream({
        context: {
          ...DEFAULT_LOCAL_SETTINGS.context,
          model_name: "removed-provider-model",
          mode: "ultra",
        },
        isMock: true,
        threadId: "model-refresh",
      }),
    { wrapper },
  );
  try {
    await act(async () => {
      await result.current.sendMessage(
        "model-refresh",
        { text: "Keep my draft", files: [] },
        undefined,
        {
          modelContext: {
            model_name: "available-model",
            mode: "flash",
            reasoning_effort: "minimal",
          },
        },
      );
    });
    expect(sdk.submit.mock.calls[0]?.[1]).toMatchObject({
      context: {
        model_name: "available-model",
        mode: "flash",
        thinking_enabled: false,
        subagent_enabled: false,
        is_plan_mode: false,
        reasoning_effort: "minimal",
      },
    });
  } finally {
    unmount();
    client.clear();
  }
});

test("while the page doesn't know the chat's choice, no way of sending names a model or a thinking time", async () => {
  sdk.submit.mockClear();
  const { useThreadStream } = await import("@/core/threads/hooks");
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(
      QueryClientProvider,
      { client },
      createElement(
        I18nContext.Provider,
        { value: { locale: "en-US", setLocale: () => undefined, t: enUS } },
        children,
      ),
    );
  const { result, unmount } = renderHook(
    () =>
      useThreadStream({
        context: {
          ...DEFAULT_LOCAL_SETTINGS.context,
          reasoning_effort: "high",
          model_name: undefined,
          mode: undefined,
          model_choice: {},
        } as never,
        isMock: true,
        threadId: "model-refresh",
      }),
    { wrapper },
  );
  try {
    // As a question's card does: nothing of the composer comes along.
    await act(async () => {
      await result.current.sendMessage("model-refresh", {
        text: "Yes",
        files: [],
      });
    });
    const { context } = JSON.parse(
      JSON.stringify(sdk.submit.mock.calls[0]?.[1]),
    ) as { context: Record<string, unknown> };
    expect(context.model_choice).toEqual({});
    for (const name of [
      "model_name",
      "mode",
      "thinking_enabled",
      "is_plan_mode",
      "subagent_enabled",
      "reasoning_effort",
    ])
      expect(context).not.toHaveProperty(name);
  } finally {
    unmount();
    client.clear();
  }
});

test.each([
  ["a message", "throws"],
  ["a repeat", "throws"],
  ["a repeat", "reports"],
] as const)(
  "the choice of %s that was refused (%s) is not taken for that of a later run from elsewhere",
  async (what, refuse) => {
    const { useThreadStream } = await import("@/core/threads/hooks");
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(
        QueryClientProvider,
        { client },
        createElement(
          I18nContext.Provider,
          { value: { locale: "en-US", setLocale: () => undefined, t: enUS } },
          children,
        ),
      );
    const admitted = rs.fn();
    const { result, unmount } = renderHook(
      () =>
        useThreadStream({
          context: {
            ...DEFAULT_LOCAL_SETTINGS.context,
            model_choice: { model_name: "strong" },
          } as never,
          isMock: true,
          threadId: "model-refresh",
          onAdmitted: admitted,
        }),
      { wrapper },
    );
    const send = () =>
      result.current.sendMessage("model-refresh", { text: "Hi", files: [] });
    const prepared = rs
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () =>
        Response.json({
          input: null,
          checkpoint: { checkpoint_id: "before" },
          metadata: {},
          target_run_id: "model-run",
        }),
      );
    try {
      await act(send);
      expect(admitted.mock.calls).toEqual([
        ["model-refresh", "model-run", { model_name: "strong" }],
      ]);
      sdk.refuse = refuse;
      await act(async () => {
        if (what === "a message") await expect(send()).rejects.toThrow();
        else await result.current.regenerateMessage("model-refresh", "answer");
      });
      act(() =>
        sdk.options!.onCreated!({
          thread_id: "model-refresh",
          run_id: "other",
        }),
      );
      expect(admitted.mock.calls[1]).toEqual([
        "model-refresh",
        "other",
        undefined,
      ]);
    } finally {
      sdk.refuse = null;
      prepared.mockRestore();
      unmount();
      client.clear();
    }
  },
);
