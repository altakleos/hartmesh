import { expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";

import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { DEFAULT_LOCAL_SETTINGS } from "@/core/settings/local";
import { SubtasksProvider, useSubtask } from "@/core/tasks/context";
import { liveSubtaskKey } from "@/core/tasks/lifecycle";
import { useThreadStream } from "@/core/threads/hooks";

type StreamOptions = {
  onCreated?: (meta: { thread_id: string; run_id: string }) => void;
  onCustomEvent?: (event: unknown, options: unknown) => void;
};
const stream = rs.hoisted(() => ({
  options: undefined as StreamOptions | undefined,
}));
rs.mock("@langchain/langgraph-sdk/react", () => ({
  useStream: (options: StreamOptions) => {
    stream.options = options;
    return {
      isLoading: false,
      messages: [],
      values: {},
      submit: () => undefined,
      stop: () => undefined,
    };
  },
}));

test("live details start over with each dispatch of a reused call id", () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <SubtasksProvider>{children}</SubtasksProvider>
      </I18nContext.Provider>
    </QueryClientProvider>
  );
  const { result, unmount } = renderHook(
    () => {
      useThreadStream({
        context: { ...DEFAULT_LOCAL_SETTINGS.context, model_name: undefined },
        isMock: true,
        threadId: "thread-1",
      });
      return useSubtask(liveSubtaskKey("run-1", "check"));
    },
    { wrapper },
  );
  const send = (event: object) =>
    act(() =>
      stream.options?.onCustomEvent?.(
        { task_id: "check", model_name: "model", ...event },
        {},
      ),
    );
  const step = (message_index: number, name: string, total_tokens: number) =>
    send({
      type: "task_running",
      message_index,
      message: { type: "tool", id: name, name, content: "ok" },
      usage: { input_tokens: 5, output_tokens: 5, total_tokens },
    });
  const shown = () => ({
    steps: result.current?.steps?.map(({ tool_name }) => tool_name),
    tokens: result.current?.usage?.totalTokens,
  });

  act(() =>
    stream.options?.onCreated?.({ thread_id: "thread-1", run_id: "run-1" }),
  );
  send({ type: "task_started" });
  step(1, "receipt", 40);
  step(2, "receipt_check", 80);
  expect(shown()).toEqual({ steps: ["receipt", "receipt_check"], tokens: 80 });

  // The first dispatch can be on a history page that is not loaded, so the
  // list alone cannot tell that this one shares its call id.
  send({ type: "task_started" });
  step(1, "budget", 20);
  expect(shown()).toEqual({ steps: ["budget"], tokens: 20 });

  unmount();
  client.clear();
});
