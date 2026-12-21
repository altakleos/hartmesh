import {
  afterEach,
  beforeEach,
  describe,
  expect,
  rs,
  test,
} from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { createElement, type ReactNode } from "react";

import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { applyMarks, modelLine, updateMarks } from "@/core/messages/model-line";
import { DEFAULT_LOCAL_SETTINGS } from "@/core/settings/local";

type StreamOptions = {
  onCreated?: (meta: { thread_id: string; run_id: string }) => void;
  onCustomEvent?: (event: unknown, options: unknown) => void;
  onFinish?: (
    state: { values: { messages: unknown[] } },
    meta?: { thread_id: string; run_id: string },
  ) => void;
};

const stream = rs.hoisted(() => ({
  options: undefined as StreamOptions | undefined,
  submit: rs.fn(async (_input: unknown, _options: unknown) => undefined),
}));
const notices = rs.hoisted(() => {
  const toast = Object.assign(rs.fn(), {
    error: rs.fn(),
    info: rs.fn(),
    warning: rs.fn(),
    success: rs.fn(),
    dismiss: rs.fn(),
  });
  return { toast };
});
rs.mock("sonner", () => ({ toast: notices.toast }));
rs.mock("@langchain/langgraph-sdk/react", () => ({
  useStream: (options: StreamOptions) => {
    stream.options = options;
    return {
      isLoading: false,
      messages: [],
      values: {},
      submit: stream.submit,
      stop: () => undefined,
    };
  },
}));

const SENTENCE = "Still working on it. The AI model is slow to answer.";

async function mount(modelName?: string) {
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
  const view = renderHook(
    () =>
      useThreadStream({
        context: { ...DEFAULT_LOCAL_SETTINGS.context, model_name: modelName },
        isMock: true,
        threadId: "thread-1",
      }),
    { wrapper },
  );
  return { ...view, client };
}

function retry(message: string) {
  stream.options?.onCustomEvent?.(
    { type: "llm_retry", message },
    { namespace: undefined, mutate: () => undefined },
  );
}

beforeEach(() => {
  notices.toast.mockClear();
  stream.submit.mockClear();
});
afterEach(() => {
  rs.unstubAllGlobals();
});

describe("retry notice", () => {
  test("one notice per run, in product words", async () => {
    const { unmount, client } = await mount();
    try {
      act(() => {
        stream.options?.onCreated?.({ thread_id: "thread-1", run_id: "r1" });
        retry("retry 1/3");
        retry("retry 2/3");
        retry("retry 3/3");
      });
      expect(notices.toast).toHaveBeenCalledTimes(1);
      expect(notices.toast).toHaveBeenCalledWith(SENTENCE);
      act(() => {
        stream.options?.onFinish?.(
          { values: { messages: [] } },
          { thread_id: "thread-1", run_id: "r1" },
        );
        stream.options?.onCreated?.({ thread_id: "thread-1", run_id: "r2" });
        retry("retry 1/3");
      });
      expect(notices.toast).toHaveBeenCalledTimes(2);
    } finally {
      unmount();
      client.clear();
    }
  });

  test("raw retry text stays hidden", async () => {
    const { unmount, client } = await mount();
    try {
      act(() => {
        stream.options?.onCreated?.({ thread_id: "thread-1", run_id: "r3" });
        retry("upstream 503, attempt two of three");
      });
      expect(notices.toast.mock.calls).toEqual([[SENTENCE]]);
      expect(JSON.stringify(notices.toast.mock.calls)).not.toContain(
        "upstream 503",
      );
    } finally {
      unmount();
      client.clear();
    }
  });
});

test("attribution follows a message through a replacement", () => {
  const attribution = {
    asked: "🌊".repeat(255),
    answered: "Tide",
    kind: "other_model",
  };
  expect(
    modelLine.safeParse({ ...attribution, asked: "x".repeat(256) }).success,
  ).toBe(false);
  const event = { type: "llm.stand_in", message_id: "m", line: attribution };
  const marks = updateMarks(new Map(), event);
  for (const text of ["Fragment", "Final"]) {
    const reply = { type: "ai" as const, id: "m", content: text };
    const result = applyMarks([reply], marks);
    expect(result[0]?.additional_kwargs?.model_line).toEqual(attribution);
    expect(reply).not.toHaveProperty("additional_kwargs");
  }
});

describe("model list after a run", () => {
  test("a substitution refreshes the picker", async () => {
    const { unmount, client } = await mount();
    const invalidate = rs.spyOn(client, "invalidateQueries");
    try {
      act(() => {
        stream.options?.onCustomEvent?.(
          {
            type: "llm.stand_in",
            message_id: "a",
            line: { kind: "other_model", asked: "White", answered: "Red" },
          },
          {},
        );
        stream.options?.onFinish?.(
          { values: { messages: [{ type: "ai", id: "a", content: "done" }] } },
          { thread_id: "thread-1", run_id: "next" },
        );
      });
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["models"] });
    } finally {
      unmount();
      client.clear();
    }
  });
  test("fetches the list again when a run ends in a failed answer", async () => {
    const { unmount, client } = await mount();
    const invalidate = rs.spyOn(client, "invalidateQueries");
    try {
      act(() => {
        stream.options?.onFinish?.(
          {
            values: {
              messages: [
                { id: "h", type: "human", content: "hi" },
                {
                  id: "a",
                  type: "ai",
                  content: "stored",
                  additional_kwargs: {
                    error_type: "model_failure",
                    error_reason: "did_not_answer",
                  },
                },
              ],
            },
          },
          { thread_id: "thread-1", run_id: "r4" },
        );
      });
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["models"] });
    } finally {
      unmount();
      client.clear();
    }
  });
});

describe("what a run names as its model", () => {
  function prepareRoute() {
    rs.stubGlobal(
      "fetch",
      rs.fn(
        async () =>
          new Response(
            JSON.stringify({
              input: null,
              checkpoint: { checkpoint_id: "c1" },
              metadata: {},
              target_run_id: "old-run",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
      ),
    );
  }

  test("asking again sends the stored pick", async () => {
    prepareRoute();
    const { result, unmount, client } = await mount("picked-model");
    try {
      await act(async () => {
        await result.current.regenerateMessage("thread-1", "ai-1");
      });
      const options = stream.submit.mock.calls[0]?.[1] as {
        context: Record<string, unknown>;
      };
      expect(options.context.model_name).toBe("picked-model");
    } finally {
      unmount();
      client.clear();
    }
  });

  test("asking again without a choice carries no model key", async () => {
    prepareRoute();
    const { result, unmount, client } = await mount(undefined);
    try {
      await act(async () => {
        await result.current.regenerateMessage("thread-1", "ai-1");
      });
      const options = stream.submit.mock.calls[0]?.[1] as {
        context: Record<string, unknown>;
      };
      const sent = JSON.parse(JSON.stringify(options.context)) as object;
      expect(Object.keys(sent)).not.toContain("model_name");
    } finally {
      unmount();
      client.clear();
    }
  });
});
