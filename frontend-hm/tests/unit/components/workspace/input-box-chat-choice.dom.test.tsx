import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState } from "react";

import { PromptInputProvider } from "@/components/ai-elements/prompt-input";
import { InputBox } from "@/components/workspace/input-box";
import { ThreadContext } from "@/components/workspace/messages/context";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";
import { NOTHING, choiceContext } from "@/core/models/chat-choice";
import type { Choice } from "@/core/models/chat-choice-api";
import type { ChatChoice } from "@/core/models/use-chat-choice";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
  useSearchParams: () => new URLSearchParams(),
}));
const MODELS = rs.hoisted(() => [
  {
    id: "usual",
    name: "usual",
    model: "usual",
    display_name: "Usual",
    default: true,
    supports_thinking: true,
  },
  {
    id: "one-way",
    name: "one-way",
    model: "one-way",
    display_name: "One way",
    supports_thinking: false,
  },
]);
rs.mock("@/core/models/hooks", () => ({
  useModelRecovery: () => undefined,
  useRefreshModels: () => () => undefined,
  useModels: () => ({
    models: MODELS,
    hasLoadedModels: true,
    modelsLoadedAt: 1,
    isLoading: false,
    isFetching: false,
    error: null,
    refetch: rs.fn(),
  }),
}));

const submitted = rs.fn();
const written = rs.fn();
const chosen: Partial<Choice>[] = [];

function Composer({
  first,
  agentModel,
  isLoading = false,
  isUnread = false,
  threadId = "thread-1",
}: {
  first: Choice;
  agentModel?: string;
  isLoading?: boolean;
  isUnread?: boolean;
  threadId?: string;
}) {
  const [choice, setChoice] = useState(first);
  const chatChoice: ChatChoice = {
    isLoading,
    isUnread,
    choice,
    // Not known: neither a model nor a thinking time.
    context: isLoading
      ? { model_name: undefined, mode: undefined, model_choice: {} }
      : choiceContext(choice),
    newChats: null,
    newChatsState: "known",
    unsaved: null,
    choose: (change) => {
      chosen.push(change);
      setChoice((now) => ({ ...now, ...change }));
    },
    setNewChats: () => undefined,
    retry: () => undefined,
    admitted: () => undefined,
  };
  return (
    <InputBox
      threadId={threadId}
      status="ready"
      context={chatChoice.context as never}
      chatChoice={chatChoice}
      defaultModelName={agentModel}
      onContextChange={written}
      onStop={rs.fn()}
      onSubmit={submitted}
    />
  );
}

function compose(
  first: Choice,
  props: Partial<Parameters<typeof Composer>[0]> = {},
) {
  const tree = (props: Partial<Parameters<typeof Composer>[0]>) => (
    <I18nProvider initialLocale={DEFAULT_LOCALE}>
      <QueryClientProvider client={client}>
        <AuthProvider
          initialUser={{
            id: "ann",
            email: "ann@example.test",
            system_role: "user",
            needs_setup: false,
            oauth_provider: null,
          }}
        >
          <ThreadContext.Provider
            value={{ thread: { messages: [] as never[] } as never }}
          >
            <PromptInputProvider>
              <Composer first={first} {...props} />
            </PromptInputProvider>
          </ThreadContext.Provider>
        </AuthProvider>
      </QueryClientProvider>
    </I18nProvider>
  );
  const client = new QueryClient();
  const { rerender } = render(tree(props));
  return (next: typeof props) => rerender(tree(next));
}

const open = () => fireEvent.click(screen.getByTestId("composer-options"));
const list = () => screen.getByRole("combobox", { hidden: true });

async function send() {
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  const box = screen
    .getAllByRole("textbox", { hidden: true })
    .find((element) => element.tagName === "TEXTAREA")!;
  fireEvent.change(box, { target: { value: "Hello" } });
  await act(async () => {
    fireEvent.submit(box.closest("form")!);
  });
}

beforeEach(() => {
  localStorage.clear();
  chosen.length = 0;
  submitted.mockReset();
  written.mockReset();
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => Response.json({}, { status: 404 })),
  );
});
afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
});

it("keeps what the person chooses, and what fits a model is not a choice", async () => {
  compose({ model_name: null, mode: "ultra" });
  open();
  fireEvent.change(list(), { target: { value: "one-way" } });
  fireEvent.change(list(), { target: { value: "usual" } });
  fireEvent.click(screen.getByRole("radio", { name: /Quick/ }));
  fireEvent.click(screen.getByRole("radio", { name: /Normal/ }));
  // The model thinks one way only and "Thorough" stayed; the default and "Normal" are no choice.
  expect(chosen).toEqual([
    { model_name: "one-way" },
    { model_name: null },
    { mode: "flash" },
    { mode: null },
  ]);
  expect(written).not.toHaveBeenCalled();
  expect(localStorage.length).toBe(0);
});

it("sends the displayed values, even for a model without thinking times", async () => {
  compose({ model_name: "one-way", mode: "ultra" });
  await send();
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![1].modelContext).toMatchObject({
    model_name: "one-way",
    mode: "flash",
  });
  expect(chosen).toEqual([]);
});

it("with an agent, its own model is the one that needs no choice", async () => {
  compose(NOTHING, { agentModel: "one-way" });
  open();
  fireEvent.change(list(), { target: { value: "usual" } });
  fireEvent.change(list(), { target: { value: "one-way" } });
  expect(chosen).toEqual([{ model_name: "usual" }, { model_name: null }]);
});

it("sends without a model when the choice can't be loaded: the server has it", async () => {
  compose(NOTHING, { isUnread: true });
  await send();
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![1].modelContext).toBeUndefined();
});

it("offers Send while the choice is read, and one press sends once it is known", async () => {
  const goOn = compose(
    { model_name: "one-way", mode: null },
    { isLoading: true },
  );
  await send();
  const button = screen.getByRole("button", { name: "Send" });
  expect((button as HTMLButtonElement).disabled).toBe(false);
  await send();
  expect(submitted).not.toHaveBeenCalled();
  goOn({});
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![0]).toMatchObject({ text: "Hello" });
  expect(submitted.mock.calls[0]![1].modelContext).toMatchObject({
    model_name: "one-way",
  });
});

it("sends without a model what waited for a choice that can't be loaded", async () => {
  const goOn = compose(NOTHING, { isLoading: true });
  await send();
  expect(submitted).not.toHaveBeenCalled();
  goOn({ isUnread: true });
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![1].modelContext).toBeUndefined();
});

it("sends nothing in another chat than the one that was pressed in", async () => {
  const goOn = compose(NOTHING, { isLoading: true });
  await send();
  goOn({ threadId: "thread-2" });
  await act(async () => undefined);
  expect(submitted).not.toHaveBeenCalled();
});
