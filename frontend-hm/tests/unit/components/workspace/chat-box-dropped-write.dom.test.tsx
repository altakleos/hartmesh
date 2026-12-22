import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  phone: false,
  thread: { values: {}, messages: [] as object[], isLoading: true },
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/chats/thread",
}));
rs.mock("next/dynamic", () => ({
  default:
    () =>
    ({ filepath }: { filepath?: string }) => (
      <button type="button" data-testid="file-panel">
        {filepath ?? "Files of the conversation"}
      </button>
    ),
}));
rs.mock("@/env", () => ({ env: { NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "false" } }));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => state.phone }));
rs.mock("react-resizable-panels", () => ({
  usePanelRef: () => ({ current: null }),
}));
rs.mock("@/components/ui/resizable", () => ({
  ResizablePanelGroup: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  ResizablePanel: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  ResizableHandle: () => null,
}));
rs.mock("@/components/ui/sidebar", () => ({
  useSidebar: () => ({ setOpen: () => undefined }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader" } }),
}));
rs.mock("@/components/workspace/browser-view/context", () => ({
  useMaybeBrowserView: () => null,
}));
rs.mock("@/components/workspace/sidecar/context", () => ({
  useMaybeSidecar: () => null,
}));
rs.mock("@/components/workspace/messages/context", () => ({
  useThread: () => ({ thread: state.thread }),
}));

import {
  ArtifactsProvider,
  useArtifacts,
} from "@/components/workspace/artifacts/context";
import { ChatBox } from "@/components/workspace/chats/chat-box";
import { ConversationFilesContext } from "@/components/workspace/chats/conversation-files";
import { I18nProvider } from "@/core/i18n/context";

const CALL = { id: "call-1", name: "write_file", args: { path: "/report.md" } };
const URL = "write-file:/report.md?message_id=ai-1&tool_call_id=call-1";
const WRITING = {
  id: "ai-1",
  type: "ai",
  content: "Writing it now.",
  tool_calls: [CALL],
};
const CUT = {
  ...WRITING,
  tool_calls: [],
  additional_kwargs: {
    model_length_termination: { detector: "stream_truncated_tool_call" },
  },
};
let artifacts: ReturnType<typeof useArtifacts>;

function Conversation({ notice }: { notice: boolean }) {
  artifacts = useArtifacts();
  return (
    <ChatBox threadId="thread">
      <textarea aria-label="Message" data-message-box />
      {notice && (
        <div role="status" tabIndex={-1} data-interrupted-reply="ai-1">
          The reply was interrupted.
        </div>
      )}
    </ChatBox>
  );
}

function view(notice = false) {
  return (
    <I18nProvider initialLocale="en-US">
      <ConversationFilesContext.Provider
        value={{ locked: false, sentence: null, agent: null }}
      >
        <ArtifactsProvider>
          <Conversation notice={notice} />
        </ArtifactsProvider>
      </ConversationFilesContext.Provider>
    </I18nProvider>
  );
}

/** What the running write step does by itself. */
function openAutomatically(url = URL) {
  act(() => {
    artifacts.select(url, true);
    artifacts.setOpen(true);
  });
}

function start() {
  const page = render(view());
  screen.getByRole("textbox").focus();
  return {
    receive: (
      messages: object[],
      { isLoading = true, notice = false } = {},
    ) => {
      state.thread = { values: {}, messages, isLoading };
      page.rerender(view(notice));
    },
  };
}

beforeEach(() => {
  state.phone = false;
  state.thread = { values: {}, messages: [WRITING], isLoading: true };
  window.sessionStorage.clear();
});
afterEach(cleanup);

test("closes the preview that opened by itself when its write is dropped", () => {
  const { receive } = start();
  openAutomatically();
  receive([CUT], { notice: true });
  expect(artifacts.open).toBe(false);
  // The person was typing, not in the panel.
  expect(document.activeElement).toBe(screen.getByRole("textbox"));
  // The next write of the conversation still opens.
  expect([artifacts.autoOpen, artifacts.autoSelect]).toEqual([true, true]);
});

test("moves focus out of a docked preview to the interruption", async () => {
  const { receive } = start();
  openAutomatically();
  (await screen.findByTestId("file-panel")).focus();
  receive([CUT], { notice: true });
  await waitFor(() =>
    expect(document.activeElement).toBe(screen.getByRole("status")),
  );
});

test("a phone returns to the interruption and exposes it", async () => {
  state.phone = true;
  const { receive } = start();
  openAutomatically();
  await waitFor(() =>
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull(),
  );
  receive([CUT], { notice: true });
  await waitFor(() =>
    expect(document.activeElement).toBe(screen.getByRole("status")),
  );
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a phone returns to the message box when the reply has no notice", async () => {
  state.phone = true;
  const { receive } = start();
  openAutomatically();
  await screen.findByRole("dialog");
  receive([{ ...WRITING, tool_calls: [] }], { isLoading: false });
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("textbox", { name: "Message" }),
    ),
  );
});

test("keeps the preview of a write that finished", () => {
  const { receive } = start();
  openAutomatically();
  receive(
    [
      WRITING,
      { id: "t-1", type: "tool", tool_call_id: "call-1", content: "OK" },
      { ...CUT, id: "ai-2" },
    ],
    { isLoading: false },
  );
  expect(artifacts.open).toBe(true);
});

test("keeps the preview while its message is missing or arriving again", () => {
  const { receive } = start();
  openAutomatically();
  receive([]);
  receive([], { isLoading: false });
  receive([{ ...WRITING, tool_calls: [] }]);
  receive([WRITING]);
  expect(artifacts.open).toBe(true);
});

test("keeps a dropped write the person opened", () => {
  const { receive } = start();
  openAutomatically();
  act(() => artifacts.select(URL));
  receive([CUT]);
  expect([artifacts.open, artifacts.selectedArtifact]).toEqual([true, URL]);
});

test("keeps a file the person switched to", () => {
  const { receive } = start();
  openAutomatically();
  act(() => artifacts.select("/mnt/user-data/outputs/other.md"));
  receive([CUT]);
  expect(artifacts.open).toBe(true);
  expect(artifacts.selectedArtifact).toBe("/mnt/user-data/outputs/other.md");
});

test("returns a panel the person had opened to its list of files", async () => {
  const { receive } = start();
  act(() => {
    artifacts.setArtifacts(["/mnt/user-data/outputs/other.md"]);
    artifacts.setOpen(true);
  });
  openAutomatically();
  receive([CUT]);
  expect([artifacts.open, artifacts.selectedArtifact]).toEqual([true, null]);
  expect(
    within(document.querySelector("#artifacts")!).getByRole("heading", {
      name: "Artifacts",
    }),
  ).toBeTruthy();
});
