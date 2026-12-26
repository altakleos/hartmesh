import type { Message } from "@langchain/langgraph-sdk";
import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ComponentProps } from "react";

import { PromptInputProvider } from "@/components/ai-elements/prompt-input";
import { InputBox } from "@/components/workspace/input-box";
import { ThreadContext } from "@/components/workspace/messages/context";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
  useSearchParams: () => new URLSearchParams(),
}));
rs.mock("@/core/models/hooks", () => ({
  useModelRecovery: () => undefined,
  useRefreshModels: () => () => undefined,
  useModels: () => ({
    models: [],
    hasLoadedModels: true,
    modelsLoadedAt: 1,
    isLoading: false,
    isFetching: false,
    error: null,
    refetch: rs.fn(),
  }),
}));

const LOADING = "Generating follow-up questions...";
const ask = (id = "ask-1"): Message => ({
  id,
  type: "human",
  content: "How do I start?",
});
const reply = (id = "reply-1", extra: Record<string, unknown> = {}) =>
  ({ id, type: "ai", content: "Done", ...extra }) as Message;

type View = {
  status?: "ready" | "streaming" | "error";
  threadId?: string;
  userId?: string;
  messages?: Message[];
  disabled?: boolean;
  replyIssues?: ComponentProps<typeof InputBox>["replyIssues"];
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

/** Answers the settings and suggestion requests, and records the latter. */
function serve({
  suggestions = ["What next?"],
  config,
}: {
  suggestions?: (string | Promise<string>)[];
  config?: Promise<void>;
} = {}) {
  const requests: string[] = [];
  rs.stubGlobal(
    "fetch",
    rs.fn(async (input: RequestInfo | URL) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : input.url;
      if (url.endsWith("/skills")) return Response.json({ skills: [] });
      if (url.endsWith("/suggestions/config")) {
        await config;
        return Response.json({ enabled: true, max_suggestions: 3 });
      }
      if (url.endsWith("/suggestions")) {
        const next =
          suggestions[Math.min(requests.length, suggestions.length - 1)]!;
        requests.push(url);
        return Response.json({ suggestions: [await next] });
      }
      return Response.json({}, { status: 404 });
    }),
  );
  return requests;
}

function compose(first: View = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  let view: View = {
    status: "streaming",
    messages: [ask(), reply()],
    ...first,
  };
  const tree = () => (
    <I18nProvider initialLocale={DEFAULT_LOCALE}>
      <QueryClientProvider client={queryClient}>
        <AuthProvider
          key={view.userId}
          initialUser={{
            id: view.userId ?? "user-1",
            email: "user@example.test",
            system_role: "user",
            needs_setup: false,
            oauth_provider: null,
          }}
        >
          <ThreadContext.Provider
            value={{ thread: { messages: view.messages } as never }}
          >
            <PromptInputProvider>
              <InputBox
                threadId={view.threadId ?? "thread-1"}
                status={view.status}
                disabled={view.disabled}
                replyIssues={view.replyIssues}
                context={{ mode: "flash" } as never}
                onStop={rs.fn()}
                onSubmit={rs.fn()}
              />
            </PromptInputProvider>
          </ThreadContext.Provider>
        </AuthProvider>
      </QueryClientProvider>
    </I18nProvider>
  );
  const rendered = render(tree());
  return {
    show: (next: View) => {
      view = { ...view, ...next };
      rendered.rerender(tree());
    },
    configured: () =>
      waitFor(() =>
        expect(queryClient.getQueryData(["suggestionsConfig"])).toMatchObject({
          enabled: true,
        }),
      ),
  };
}

const chip = (name = "What next?") => screen.queryByRole("button", { name });
const shown = (name = "What next?") => screen.findByRole("button", { name });
const forThread = (id: string) =>
  expect.stringContaining(`/threads/${id}/suggestions`);
/** Lets every request that could have started do so. */
const settle = () =>
  act(async () => {
    await new Promise<void>((done) => setTimeout(done, 0));
  });

beforeEach(() => window.sessionStorage.clear());
afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  rs.unstubAllGlobals();
});

describe("follow-up suggestions wait for what they need", () => {
  it("asks once when the settings arrive after the reply", async () => {
    const config = deferred<void>();
    const requests = serve({ config: config.promise });
    const { show } = compose();
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
    config.resolve();
    await shown();
    expect(requests).toEqual([forThread("thread-1")]);
  });

  it("asks once when the conversation's own details arrive last", async () => {
    const requests = serve();
    const { show, configured } = compose({ disabled: true });
    await configured();
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
    show({ disabled: false });
    await shown();
    show({ disabled: true });
    show({ disabled: false });
    await settle();
    expect(requests).toEqual([forThread("thread-1")]);
  });

  it("asks once the reply itself is on screen", async () => {
    const requests = serve();
    const { show, configured } = compose({ messages: [ask()] });
    await configured();
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
    show({ messages: [ask(), reply()] });
    await shown();
    expect(requests).toHaveLength(1);
  });

  it("asks again when a reload of the messages cut the request off", async () => {
    const first = deferred<string>();
    const requests = serve({ suggestions: [first.promise, "What next?"] });
    const { show, configured } = compose();
    await configured();
    show({ status: "ready" });
    await waitFor(() => expect(requests).toHaveLength(1));
    show({ messages: [] });
    expect(screen.queryByText(LOADING)).toBeNull();
    show({ messages: [ask(), reply()] });
    await shown();
    await act(async () => first.resolve("Old question"));
    expect(chip("Old question")).toBeNull();
    expect(requests).toHaveLength(2);
  });
});

describe("follow-up suggestions belong to one reply", () => {
  it("drops a waiting reply when the conversation changes", async () => {
    const config = deferred<void>();
    const requests = serve({ config: config.promise });
    const { show, configured } = compose();
    show({ status: "ready" });
    show({ threadId: "thread-2" });
    config.resolve();
    await configured();
    await settle();
    expect(requests).toEqual([]);

    show({ status: "streaming", messages: [ask("ask-2")] });
    show({ status: "ready", messages: [ask("ask-2"), reply("reply-2")] });
    await shown();
    expect(requests).toEqual([forThread("thread-2")]);
  });

  it("drops a waiting reply when a later one takes its place", async () => {
    const config = deferred<void>();
    const requests = serve({ config: config.promise });
    const { show, configured } = compose();
    show({ status: "ready" });
    show({ messages: [ask(), reply(), ask("ask-2"), reply("reply-2")] });
    config.resolve();
    await configured();
    await settle();
    expect(requests).toEqual([]);
  });

  it("waits for the new reply while the page still shows the one before", async () => {
    const requests = serve();
    const { show, configured } = compose({ status: "ready" });
    await configured();
    // The sent message is on the page before the run is.
    show({ messages: [ask(), reply(), ask("ask-2")] });
    show({ status: "streaming", messages: [ask(), reply(), ask("ask-2")] });
    // The run can end a moment before its messages are on the page.
    show({ status: "ready", messages: [ask(), reply()] });
    await settle();
    expect(requests).toEqual([]);
    show({ messages: [ask(), reply(), ask("ask-2"), reply("reply-2")] });
    await shown();
    expect(requests).toHaveLength(1);
  });

  it("waits for the new reply in later turns too", async () => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    show({ status: "ready" });
    await shown();
    expect(requests).toHaveLength(1);
    show({ status: "streaming", messages: [ask(), reply(), ask("ask-2")] });
    show({ status: "ready", messages: [ask(), reply()] });
    await settle();
    expect(requests).toHaveLength(1);
    show({ messages: [ask(), reply(), ask("ask-2"), reply("reply-2")] });
    await shown();
    expect(requests).toHaveLength(2);
  });

  it("does not take one conversation's running reply for another's", async () => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    // The status can still be the previous conversation's for a moment.
    show({ threadId: "thread-2" });
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
  });

  it("does not keep a stop for the next conversation", async () => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    fireEvent.click(screen.getByRole("button", { name: /stop/i }));
    show({ threadId: "thread-2", status: "ready" });
    show({ status: "streaming", messages: [ask("ask-2")] });
    show({ status: "ready", messages: [ask("ask-2"), reply("reply-2")] });
    await shown();
    expect(requests).toEqual([forThread("thread-2")]);
  });

  it.each([
    ["conversation", { threadId: "thread-2" }],
    ["account", { userId: "user-2" }],
    ["turn", { messages: [ask(), reply(), ask("ask-2")] }],
    ["reply", { messages: [ask(), reply(), ask("ask-2"), reply("reply-2")] }],
  ] as [string, View][])(
    "discards a late answer and shown chips when the %s changes",
    async (_, change) => {
      const late = deferred<string>();
      const requests = serve({ suggestions: [late.promise] });
      const { show, configured } = compose();
      await configured();
      show({ status: "ready" });
      await screen.findByText(LOADING);
      show(change);
      await act(async () => late.resolve("Old question"));
      await settle();
      expect(chip("Old question")).toBeNull();
      expect(screen.queryByText(LOADING)).toBeNull();
      expect(requests).toHaveLength(1);

      cleanup();
      serve();
      const again = compose();
      await again.configured();
      again.show({ status: "ready" });
      await shown();
      again.show(change);
      await settle();
      expect(chip()).toBeNull();
    },
  );

  it("does not carry a chosen suggestion's dialog into another conversation", async () => {
    serve();
    const { show, configured } = compose();
    await configured();
    show({ status: "ready" });
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "My draft" },
    });
    fireEvent.click(await shown());
    expect(screen.getByRole("dialog")).toBeTruthy();
    show({ threadId: "thread-2" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not bring an earlier turn's chips back after a failed turn", async () => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    show({ status: "ready" });
    await shown();
    show({ status: "streaming", messages: [ask(), reply(), ask("ask-2")] });
    expect(chip()).toBeNull();
    show({ status: "error" });
    expect(chip()).toBeNull();
    show({ status: "ready" });
    await settle();
    expect(chip()).toBeNull();
    expect(requests).toHaveLength(1);
  });
});

describe("follow-up suggestions need a visible successful reply", () => {
  it.each(["error", "stop"])("skips a turn that ended in %s", async (end) => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    if (end === "stop")
      fireEvent.click(screen.getByRole("button", { name: /stop/i }));
    else show({ status: "error" });
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
    expect(screen.queryByText(LOADING)).toBeNull();
  });

  it.each([
    ["stopped", { turn_outcome: "stopped" }],
    ["interrupted", { turn_outcome: "interrupted" }],
    ["a model failure", { error_type: "model_failure" }],
    ["a server fallback", { deerflow_error_fallback: true }],
  ])("skips a reply recorded as %s", async (_, additional_kwargs) => {
    const requests = serve();
    const { show, configured } = compose({
      messages: [ask(), reply("reply-1", { additional_kwargs })],
    });
    await configured();
    show({ status: "ready" });
    await settle();
    expect(requests).toEqual([]);
  });

  it.each(["stopped", "interrupted"] as const)(
    "skips a reply this page saw %s",
    async (kind) => {
      const requests = serve();
      const { show, configured } = compose();
      await configured();
      show({
        status: "ready",
        replyIssues: [{ runId: "run-1", anchorId: "ask-1", kind }],
      });
      await settle();
      expect(requests).toEqual([]);
    },
  );

  it("waits while a lost reply is being fetched again", async () => {
    const requests = serve();
    const { show, configured } = compose();
    await configured();
    const lost = { runId: "run-1", anchorId: "ask-1" };
    show({
      status: "ready",
      replyIssues: [{ ...lost, kind: "reconnecting" }],
    });
    await settle();
    expect(requests).toEqual([]);
    show({ replyIssues: [] });
    await shown();
    expect(requests).toHaveLength(1);
  });

  it.each([
    ["no answer", []],
    [
      "a question to the person",
      [
        reply("asks", {
          content: "",
          tool_calls: [{ id: "q", name: "ask_clarification", args: {} }],
        }),
        {
          id: "question",
          type: "tool",
          name: "ask_clarification",
          tool_call_id: "q",
          content: "Which region?",
        },
      ],
    ],
    [
      "narration beside calls it cannot read",
      [reply("step", { tool_calls: '[{"id":"q"' })],
    ],
    [
      "a cut reply",
      [reply("cut", { response_metadata: { stream_truncated: true } })],
    ],
    [
      "a hidden message",
      [reply("hidden", { additional_kwargs: { hide_from_ui: true } })],
    ],
  ])(
    "does not reuse the earlier reply when a turn ends in %s",
    async (_, end) => {
      const requests = serve();
      const { show, configured } = compose({
        messages: [ask(), reply(), ask("ask-2"), ...(end as Message[])],
      });
      await configured();
      show({ status: "ready" });
      await settle();
      expect(requests).toEqual([]);
      expect(screen.queryByText(LOADING)).toBeNull();
    },
  );
});

describe("the button for the running reply", () => {
  it("says what it stops, and shows the short word", () => {
    serve();
    compose();
    const stop = screen.getByRole("button", { name: "Stop current work" });
    expect(stop.textContent?.trim()).toBe("Stop");
  });
});
