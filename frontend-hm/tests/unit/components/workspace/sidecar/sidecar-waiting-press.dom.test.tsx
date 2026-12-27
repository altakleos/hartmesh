import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";

import { SidecarPanel } from "@/components/workspace/sidecar/sidecar-panel";
import { AuthProvider } from "@/core/auth/AuthProvider";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";

/** What changes in the side chat's box while a press of "Send" waits. */

const sendMessage = rs.hoisted(() =>
  rs.fn(async (..._: unknown[]) => undefined),
);
const state = rs.hoisted(() => ({
  isLoading: true,
  references: [] as { id: string; context: unknown }[],
  created: 0,
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
  useSearchParams: () => new URLSearchParams(),
}));
rs.mock("@/components/workspace/sidecar/context", () => ({
  useSidecar: () => ({
    open: true,
    parentThreadId: "parent",
    sidecarThreadId: "aside",
    activeReferences: state.references,
    artifactEdit: null,
    context: {},
    setContext: () => undefined,
    clearActiveReferences: () => undefined,
    clearArtifactEdit: () => undefined,
    chatChoice: {
      isLoading: state.isLoading,
      isUnread: false,
      context: { model_name: undefined },
    },
  }),
}));
rs.mock("@/core/file-areas/file-action-lifetime", () => ({
  useFileActionLifetime: () => ({ active: true }),
}));
rs.mock("@/core/sidecar", () => ({
  buildParentConversationContext: () => "",
  buildReferenceMessageMetadata: (contexts: unknown[]) => ({
    quoted: contexts,
  }),
  buildSidecarContextPrompt: () => "",
  isSameSidecarContext: () => false,
}));
rs.mock("@/core/threads/hooks", () => ({
  ThreadSendNotAdmittedError: class extends Error {},
  useDeleteThread: () => ({ mutateAsync: rs.fn(), isPending: false }),
  useThreadStream: () => ({
    thread: { messages: [], isLoading: false },
    sendMessage,
    resendMessage: rs.fn(),
    clearComposerSendFailure: () => undefined,
    isUploading: false,
    isHistoryLoading: false,
  }),
}));
rs.mock("@/core/models/hooks", () => ({
  useModelRecovery: () => undefined,
  useModels: () => ({
    models: [{ id: "usual", name: "usual", default: true }],
    modelsLoadedAt: 1,
    hasLoadedModels: true,
    error: null,
    isFetching: false,
    refetch: rs.fn(),
  }),
}));
rs.mock("@/core/uploads", () => ({
  ...rs.requireActual<object>("@/core/uploads"),
  useUploadLimits: () => ({ data: { max_total_size: 5 } }),
  validateUploadLimits: (_: unknown, files: File[]) => ({
    violations:
      files.reduce((sum, file) => sum + file.size, 0) > 5
        ? [{ code: "max_total_size", files, limit: 5 }]
        : [],
  }),
}));
rs.mock("@/core/agents", () => ({ useAgent: () => ({ agent: null }) }));
rs.mock("@/core/artifacts/conversation-sharing", () => ({
  useConversationSharing: () => undefined,
}));
rs.mock("@/components/workspace/messages", () => ({
  MessageList: () => null,
  MESSAGE_LIST_DEFAULT_PADDING_BOTTOM: 0,
}));
rs.mock("@/components/workspace/messages/context", () => ({
  useThread: () => ({ thread: { messages: [] } }),
}));
rs.mock("@/components/workspace/sidecar/reference-attachments", () => ({
  ReferenceAttachmentSummary: () => null,
}));
rs.mock("@/components/workspace/sidecar/sidecar-model-selector", () => ({
  SidecarModelSelector: () => null,
}));

function open() {
  const client = new QueryClient();
  const tree = () => (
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
          <SidecarPanel />
        </AuthProvider>
      </QueryClientProvider>
    </I18nProvider>
  );
  const view = render(tree());
  /** The chat's choice of model has arrived. */
  return async () => {
    state.isLoading = false;
    await act(async () => view.rerender(tree()));
  };
}

const box = () => screen.getByRole("textbox");
const attach = (name: string, content: string) =>
  fireEvent.change(screen.getByLabelText("Upload files"), {
    target: { files: [new File([content], name, { type: "text/plain" })] },
  });
const removeFirst = () =>
  fireEvent.click(
    screen.getAllByRole("button", { name: "Remove attachment" })[0]!,
  );
const press = () =>
  act(async () => {
    fireEvent.submit(box().closest("form")!);
  });
const sent = () =>
  sendMessage.mock.calls[0] as unknown as [
    string,
    { files: { filename: string }[] },
    unknown,
    { additionalKwargs: { quoted?: unknown[] } },
  ];

beforeEach(() => {
  state.isLoading = true;
  state.references = [];
  sendMessage.mockClear();
  let made = 0;
  rs.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:${++made}`);
  rs.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
});
afterEach(cleanup);

test("a removed file and passage do not go with a press that waited", async () => {
  state.references = [
    { id: "kept", context: "kept" },
    { id: "removed", context: "removed" },
  ];
  const arrive = open();
  fireEvent.change(box(), { target: { value: "Count them." } });
  attach("removed.txt", "x");
  attach("kept.txt", "x");
  await press();
  removeFirst();
  state.references = [{ id: "kept", context: "kept" }];
  await arrive();
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(sent()[1].files.map((file) => file.filename)).toEqual(["kept.txt"]);
  expect(sent()[3].additionalKwargs.quoted).toEqual(["kept"]);
});

test("a removed file does not count toward the size limit", async () => {
  const arrive = open();
  fireEvent.change(box(), { target: { value: "Count them." } });
  attach("large.txt", "123456");
  await press();
  removeFirst();
  await arrive();
  expect(sendMessage).toHaveBeenCalledTimes(1);
});

test("nothing goes when the only file is removed while the press waits", async () => {
  const arrive = open();
  attach("removed.txt", "x");
  await press();
  removeFirst();
  await arrive();
  expect(sendMessage).not.toHaveBeenCalled();
});
