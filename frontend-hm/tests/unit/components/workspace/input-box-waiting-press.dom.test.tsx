import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { PromptInputProvider } from "@/components/ai-elements/prompt-input";
import { InputBox } from "@/components/workspace/input-box";
import { ThreadContext } from "@/components/workspace/messages/context";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";
import { NOTHING } from "@/core/models/chat-choice";
import type { ChatChoice } from "@/core/models/use-chat-choice";

/** What changes in the message box while a press of "Send" waits. */

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
  useSearchParams: () => new URLSearchParams(),
}));
rs.mock("@/core/models/hooks", () => ({
  useModelRecovery: () => undefined,
  useRefreshModels: () => () => undefined,
  useModels: () => ({
    models: [
      {
        id: "usual",
        name: "usual",
        model: "usual",
        display_name: "Usual",
        default: true,
      },
    ],
    hasLoadedModels: true,
    modelsLoadedAt: 1,
    isLoading: false,
    isFetching: false,
    error: null,
    refetch: rs.fn(),
  }),
}));

/** The chips that other parts of the app hand to the message box. */
const chips = rs.hoisted(() => ({
  saved: [] as { file: { path: string; size: number }; sourceTitle: string }[],
  passages: [] as { id: string; title: string }[],
  quotes: [] as { id: string; context: unknown }[],
}));
rs.mock("@/core/threads/composer-imports", () => ({
  useComposerImports: () => ({
    owner: {},
    chips: chips.saved,
    add: () => undefined,
    remove: () => undefined,
  }),
}));
rs.mock("@/core/threads/composer-references", () => ({
  pasteSelection: () => null,
  useComposerReferences: () => ({
    references: chips.passages,
    cancelLookups: () => undefined,
    remove: () => undefined,
    pasted: () => undefined,
  }),
}));
rs.mock("@/components/workspace/sidecar/context", () => ({
  useMaybeSidecar: () => ({
    conversationQuotes: chips.quotes,
    clearConversationQuotes: () => undefined,
  }),
}));
rs.mock("@/components/workspace/sidecar/reference-attachments", () => ({
  ReferenceAttachmentSummary: () => null,
}));
const submitted = rs.fn();
const busy = rs.fn(async () => undefined);
type Props = {
  isLoading?: boolean;
  status?: "ready" | "streaming";
  queues?: boolean;
};

function compose(first: Props = { isLoading: true }) {
  const client = new QueryClient();
  const tree = ({
    isLoading = false,
    status = "ready",
    queues = false,
  }: Props) => {
    const chatChoice: ChatChoice = {
      isLoading,
      isUnread: false,
      choice: NOTHING,
      context: { model_name: undefined, mode: undefined, model_choice: {} },
      newChats: null,
      newChatsState: "known",
      unsaved: null,
      choose: () => undefined,
      setNewChats: () => undefined,
      retry: () => undefined,
      admitted: () => undefined,
    };
    return (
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
                <InputBox
                  threadId="thread-1"
                  status={status}
                  context={chatChoice.context as never}
                  chatChoice={chatChoice}
                  onContextChange={rs.fn()}
                  onStop={rs.fn()}
                  onSubmit={submitted}
                  onBusySubmit={queues ? busy : undefined}
                />
              </PromptInputProvider>
            </ThreadContext.Provider>
          </AuthProvider>
        </QueryClientProvider>
      </I18nProvider>
    );
  };
  const view = render(tree(first));
  return (next: Props) => view.rerender(tree(next));
}

const box = () =>
  screen
    .getAllByRole("textbox", { hidden: true })
    .find((element) => element.tagName === "TEXTAREA") as HTMLTextAreaElement;
const write = (value: string) => fireEvent.change(box(), { target: { value } });
const attach = (...names: string[]) =>
  fireEvent.change(screen.getAllByLabelText("Upload files")[0]!, {
    target: {
      files: names.map((name) => new File(["x"], name, { type: "text/plain" })),
    },
  });
const remove = (name: string) =>
  fireEvent.click(screen.getByLabelText(`Remove ${name}`));
const press = () =>
  act(async () => {
    fireEvent.submit(box().closest("form")!);
  });
const names = () =>
  (submitted.mock.calls[0]![0] as { files: { filename: string }[] }).files.map(
    (file) => file.filename,
  );

beforeEach(() => {
  chips.saved = [];
  chips.passages = [];
  chips.quotes = [];
  localStorage.clear();
  sessionStorage.clear();
  submitted.mockReset();
  busy.mockClear();
  // jsdom's files are not Node's blobs.
  let made = 0;
  rs.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:${++made}`);
  rs.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => Response.json({}, { status: 404 })),
  );
});
afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
});

test("a file removed while the press waits does not go; text and added files stay as they were at the press", async () => {
  const change = compose();
  write("Count them.");
  attach("kept.txt", "removed.txt");
  await press();
  remove("removed.txt");
  attach("later.txt");
  write("Count them. And the lids.");
  change({});
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![0]).toMatchObject({ text: "Count them." });
  expect(names()).toEqual(["kept.txt"]);
  // What was not sent is still there.
  expect(screen.getByLabelText("Remove later.txt")).toBeTruthy();
  expect(box().value).toBe("Count them. And the lids.");
});

test("nothing goes when all that was to be sent is removed", async () => {
  const change = compose();
  attach("removed.txt");
  await press();
  remove("removed.txt");
  change({});
  await act(async () => undefined);
  expect(submitted).not.toHaveBeenCalled();
});

test("a saved file, a passage and a quote removed while the press waits do not go", async () => {
  const saved = (path: string) => ({
    file: { path, filename: path, size: 1 },
    sourceTitle: "Shelves",
  });
  const passage = (id: string) => ({ id, title: id });
  const quote = (id: string) => ({
    id,
    context: { label: id, role: "user", content: id, messageId: id },
  });
  chips.saved = [saved("kept"), saved("removed")];
  chips.passages = [passage("kept"), passage("removed")];
  chips.quotes = [quote("kept"), quote("removed")];
  const change = compose();
  write("Count them.");
  await press();
  chips.saved = [saved("kept"), saved("later")];
  chips.passages = [passage("kept"), passage("later")];
  chips.quotes = [quote("kept"), quote("later")];
  change({});
  await waitFor(() => expect(submitted).toHaveBeenCalledTimes(1));
  expect(submitted.mock.calls[0]![1]).toMatchObject({
    savedFiles: [{ path: "kept" }],
    conversationReferences: ["kept"],
    additionalInputMessages: [
      { additional_kwargs: { referenced_message_ids: ["kept"] } },
    ],
  });
});

test("a run that starts while the press waits gets the message as a press would then", async () => {
  const change = compose({ isLoading: true, queues: true });
  write("Count them.");
  attach("kept.txt", "removed.txt");
  await press();
  remove("removed.txt");
  change({ isLoading: true, queues: true, status: "streaming" });
  change({ queues: true, status: "streaming" });
  await waitFor(() => expect(busy).toHaveBeenCalledTimes(1));
  const [text, mode, , files] = busy.mock.calls[0] as unknown as [
    string,
    string,
    unknown,
    File[],
  ];
  expect([text, mode, files.map((file) => file.name)]).toEqual([
    "Count them.",
    "queue",
    ["kept.txt"],
  ]);
  expect(submitted).not.toHaveBeenCalled();
});

test("where a running chat takes no message, one that waited stays in the box", async () => {
  const change = compose();
  write("Count them.");
  await press();
  change({ status: "streaming" });
  await act(async () => undefined);
  expect(submitted).not.toHaveBeenCalled();
  expect(busy).not.toHaveBeenCalled();
  expect(box().value).toBe("Count them.");
});
