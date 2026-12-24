import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, within } from "@testing-library/react";

const actions = rs.hoisted(() => ({
  pin: rs.fn(),
  download: rs.fn(),
  navigate: rs.fn(),
  remove: rs.fn(),
  openBrowser: rs.fn(),
  closeBrowser: rs.fn(),
  activeTasks: [] as unknown[],
  sharedEntry: undefined as OwnSnapshot | undefined,
  announcedCopy: undefined as string | null | undefined,
}));

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: actions.navigate }),
}));
rs.mock("@/components/ui/sidebar", () => ({
  useSidebar: () => ({ isMobile: true, open: false }),
  SidebarTrigger: () => null,
}));
rs.mock("@/components/workspace/artifacts/context", () => ({
  useArtifacts: () => ({ artifacts: [], setOpen: rs.fn() }),
}));
rs.mock("@/components/workspace/artifacts/artifact-file-list", () => ({
  ArtifactFileList: () => null,
}));
rs.mock("@/components/workspace/browser-view/context", () => ({
  useMaybeBrowserView: () => ({
    open: false,
    close: actions.closeBrowser,
    openPanel: actions.openBrowser,
  }),
}));
rs.mock("@/components/workspace/conversation-extension-actions", () => ({
  useConversationExtensionActions: () => ({ groups: [], running: null }),
}));
rs.mock("@/components/workspace/sidecar/context", () => ({
  useMaybeSidecar: () => null,
}));
rs.mock("@/components/workspace/sidecar/sidecar-trigger", () => ({
  useSidecarAction: () => null,
}));
rs.mock("@/components/workspace/export-trigger", () => ({
  useConversationExport: () => ({
    available: true,
    download: actions.download,
  }),
}));
rs.mock("@/components/workspace/messages/context", () => ({
  useThread: () => ({
    thread: { messages: [], values: { title: "Inventory" } },
    isMock: false,
  }),
}));
rs.mock("@/components/workspace/shared-conversations/share-trigger", () => ({
  ConversationShareDialog: () => null,
  useConversationSharing: () => ({
    allowed: false,
    draft: {},
    entry: actions.sharedEntry,
    recentAction:
      actions.announcedCopy !== undefined
        ? { publication: actions.announcedCopy }
        : null,
  }),
}));
rs.mock("@/components/workspace/thread-background-tasks", () => ({
  ThreadBackgroundTasks: () => <p>Background panel</p>,
  useConversationBackgroundTasks: () => ({
    enabled: true,
    activeTasks: actions.activeTasks,
  }),
}));
rs.mock("@/components/workspace/thread-delete-dialog", () => ({
  useThreadDeleteDialog: () => actions.remove,
}));
rs.mock("@/components/workspace/thread-subagent-batches", () => ({
  ThreadSubagentBatches: () => null,
  useConversationJobs: () => ({ visible: true, activeCount: 0 }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "owner" } }),
}));
rs.mock("@/core/features", () => ({ useDocumentTitle: () => undefined }));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useThreadScheduledTasks: () => ({ data: [] }),
}));
rs.mock("@/core/threads/hooks", () => ({
  usePinThread: () => ({ mutate: actions.pin }),
  useRenameThread: () => ({}),
}));

import { ConversationHeader } from "@/components/workspace/chats/conversation-header";
import type { OwnSnapshot } from "@/core/shared-conversations/protocol";
import type { AgentThread } from "@/core/threads/types";

import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const metadata = {
  thread_id: "thread",
  owner_user_id: "owner",
  values: { title: "Inventory", messages: [] },
  agent_instance: null,
  metadata: {},
  status: "idle",
  interrupts: {},
  created_at: "",
  updated_at: "",
} satisfies AgentThread;

function show() {
  return renderSynth(
    <ConversationHeader
      threadId="thread"
      metadata={metadata}
      isNew={false}
      legacyCapabilities
      browserEnabled
    />,
  );
}
function openMenu() {
  fireEvent.click(
    screen.getByRole("button", { name: "More for this conversation" }),
  );
  return within(screen.getByRole("dialog", { name: "Inventory" }));
}
beforeEach(() => {
  actions.activeTasks = [];
  actions.sharedEntry = undefined;
  actions.announcedCopy = undefined;
  rs.clearAllMocks();
});
afterEach(cleanSynth);

test("worded rows open the existing tools or invoke the conversation action", () => {
  show();
  const menu = openMenu();
  fireEvent.click(menu.getByRole("button", { name: "Pin chat" }));
  expect(actions.pin).toHaveBeenCalledWith(
    { threadId: "thread", pinned: true },
    expect.anything(),
  );
  fireEvent.click(
    menu.getByRole("button", { name: "Download this conversation" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "As text (Markdown)" }));
  expect(actions.download).toHaveBeenCalledWith("markdown");
  fireEvent.click(
    openMenu().getByRole("button", { name: "Download this conversation" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "As data (JSON)" }));
  expect(actions.download).toHaveBeenCalledWith("json");
  fireEvent.click(
    openMenu().getByRole("button", { name: /Files in this conversation/ }),
  );
  expect(screen.getByText("No files in this conversation yet.")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  fireEvent.click(
    openMenu().getByRole("button", {
      name: "Scheduled tasks of this conversation None yet",
    }),
  );
  expect(actions.navigate).toHaveBeenCalledWith(
    "/workspace/scheduled-tasks?conversation=thread",
  );
  fireEvent.click(
    openMenu().getByRole("button", { name: "Open browser panel" }),
  );
  expect(actions.openBrowser).toHaveBeenCalled();
  fireEvent.click(
    openMenu().getByRole("button", { name: "Delete conversation…" }),
  );
  expect(actions.remove).toHaveBeenCalledWith(
    expect.objectContaining({ thread: metadata, hasSideChat: false }),
  );
});

test("a running task adds a mark to More and a description to its row", () => {
  actions.activeTasks = [{}];
  show();
  expect(screen.getByTestId("conversation-activity")).toBeDefined();
  const menu = openMenu();
  const row = menu.getByTestId("background-tasks-trigger");
  expect(row.textContent).toBe("Background work1 running");
  fireEvent.click(row);
  expect(screen.getByText("Background panel")).toBeDefined();
});

test("an existing copy is visible on load and only local sharing actions populate the live region", () => {
  const copy = "A copy is shared with everyone at the company.";
  actions.sharedEntry = {
    thread_id: "thread",
    publication_id: "shared-inventory",
    published_at: "2026-09-30T16:00:00Z",
    can_remove: true,
    current: true,
  };
  const view = show();
  const status = screen.getByRole("status");
  expect(status.textContent).toBe("");
  expect(screen.getByText(copy)).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Open the copy" }).getAttribute("href"),
  ).toBe("/workspace/files/conversations/shared-inventory");
  const refresh = () =>
    view.show(
      <ConversationHeader
        threadId="thread"
        metadata={metadata}
        isNew={false}
        legacyCapabilities
        browserEnabled
      />,
    );
  actions.announcedCopy = "shared-inventory";
  refresh();
  expect(status.textContent).toBe(copy);
  expect(screen.getByRole("status")).toBe(status);
  actions.sharedEntry = undefined;
  actions.announcedCopy = null;
  refresh();
  expect(status.textContent).toBe(
    "No longer shared. Nobody else can open the copy now.",
  );
  expect(screen.queryByRole("link", { name: "Open the copy" })).toBeNull();
});
