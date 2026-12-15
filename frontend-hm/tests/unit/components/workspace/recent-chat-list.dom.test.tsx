import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  threads: [] as AgentThread[],
  pending: false,
  current: "",
  paused: false,
  unreachable: false,
  failures: 0,
}));
rs.mock("@/core/threads/hooks", () => ({
  useInfiniteThreads: () => ({
    data: state.pending ? undefined : { pages: [state.threads] },
    hasNextPage: false,
    isPending: state.pending,
    failureCount: state.failures,
    fetchStatus: state.paused ? "paused" : "fetching",
  }),
  usePinThread: () => ({ mutate: rs.fn() }),
  useRenameThread: () => ({ mutate: rs.fn() }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", email: "reader@example.com", system_role: "user" },
    connectionStatus: state.unreachable ? "unreachable" : "online",
  }),
}));
rs.mock("@/core/people/api", () => ({ getPeople: rs.fn() }));
rs.mock("next/navigation", () => ({
  useParams: () => ({ thread_id: state.current }),
  usePathname: () => "/workspace/chats",
  useRouter: () => ({ push: rs.fn() }),
}));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));
rs.mock("@/env", () => ({ env: { NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "false" } }));
rs.mock("@/components/workspace/conversation-extension-actions", () => ({
  ConversationExtensionActions: () => null,
}));
rs.mock("@/components/workspace/thread-delete-dialog", () => ({
  useThreadDeleteDialog: () => rs.fn(),
}));

import { SidebarProvider } from "@/components/ui/sidebar";
import { RecentChatList } from "@/components/workspace/recent-chat-list";
import { I18nProvider } from "@/core/i18n/context";
import { getPeople } from "@/core/people/api";
import { recentChatReadStatus } from "@/core/threads/recent-read-status";
import type { AgentThread } from "@/core/threads/types";

const clients: QueryClient[] = [];
function thread(id: string, title: string): AgentThread {
  return {
    thread_id: id,
    created_at: "2026-10-16T00:00:00Z",
    updated_at: "2026-10-16T00:00:00Z",
    status: "idle",
    metadata: {},
    values: { title, messages: [] },
    interrupts: {},
  };
}
function recentList(client: QueryClient) {
  return (
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="en-US">
        <SidebarProvider>
          <RecentChatList />
        </SidebarProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
}
function show() {
  const client = new QueryClient();
  clients.push(client);
  return render(recentList(client));
}
beforeEach(() => {
  state.pending = false;
  state.current = "";
  state.paused = false;
  state.unreachable = false;
  state.failures = 0;
  rs.mocked(getPeople)
    .mockReset()
    .mockImplementation(async (ids) => ({
      users: ids.map((id) => ({
        id,
        email: `${id}@example.com`,
        name: id === "lee" ? "Lee Patton" : null,
        active: true,
      })),
    }));
});

test("shows a loading failure for a paused connection, unreachable server or failed query attempt", () => {
  state.pending = true;
  state.paused = true;
  const view = show();
  expect(screen.getByRole("alert").textContent).toBe(
    "Your chats could not be loaded.",
  );
  expect(screen.getByRole("button", { name: "Try again" })).toBeDefined();
  expect(screen.queryByText("Loading…")).toBeNull();
  state.paused = false;
  state.unreachable = true;
  view.rerender(recentList(clients.at(-1)!));
  expect(screen.getByRole("alert").textContent).toBe(
    "Your chats could not be loaded.",
  );
  state.unreachable = false;
  state.failures = 1;
  view.rerender(recentList(clients.at(-1)!));
  expect(screen.getByRole("alert").textContent).toBe(
    "Your chats could not be loaded.",
  );
  expect(screen.queryByText("Loading…")).toBeNull();
});

test("reports a failed read before the query settles and shows chats on automatic recovery", () => {
  state.pending = true;
  const view = show();
  const client = clients.at(-1)!;
  expect(screen.getByRole("status").textContent).toBe("Loading…");
  act(() => recentChatReadStatus(client).setFailed(true));
  const alert = screen.getByRole("alert");
  expect(alert.textContent).toBe("Your chats could not be loaded.");
  act(() => recentChatReadStatus(client).setFailed(true));
  expect(screen.getByRole("alert")).toBe(alert);
  state.pending = false;
  state.threads = [thread("shift-notes", "Warehouse shift notes")];
  act(() => recentChatReadStatus(client).setFailed(false));
  view.rerender(recentList(client));
  expect(
    screen.getByRole("link", { name: "Warehouse shift notes" }),
  ).toBeDefined();
  expect(screen.queryByRole("alert")).toBeNull();
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
});

test("keeps ordinary chat titles and makes no directory request for them", () => {
  state.threads = [thread("ordinary", "A regular chat")];
  show();
  expect(
    screen.getByRole("link", { name: "A regular chat" }).getAttribute("href"),
  ).toBe("/workspace/chats/ordinary");
  expect(screen.queryByRole("img", { name: "Synth" })).toBeNull();
  expect(getPeople).not.toHaveBeenCalled();
});
test("shows the bound synth below the title and keeps its qualified avatar", () => {
  state.threads = [
    {
      ...thread("bound", "Quarterly review"),
      agent_instance: {
        id: "a".repeat(32),
        name: "Researcher",
        status: "active",
        requester_id: "reader",
      },
    },
  ];
  show();
  const link = screen.getByRole("link", {
    name: "Quarterly review, with Researcher",
  });
  expect(link.getAttribute("href")).toBe("/workspace/chats/bound");
  expect(screen.getByRole("img", { name: "Synth" })).toBeDefined();
  expect(getPeople).not.toHaveBeenCalled();
});
test("resolves colleagues across visible rows in one batch without granting agent navigation", async () => {
  state.threads = ["lee", "sam"].map((id) => ({
    ...thread(id, `${id} conversation`),
    agent_instance: {
      id: "a".repeat(32),
      name: "Researcher",
      status: "active",
      requester_id: id,
    },
  }));
  show();
  const named = await screen.findByRole("link", {
    name: "lee conversation, with Researcher, Lee Patton's conversation",
  });
  expect(named.textContent).toContain("Researcher · with Lee Patton");
  const byAddress = screen.getByRole("link", {
    name: "sam conversation, with Researcher, sam@example.com's conversation",
  });
  expect(byAddress.textContent).toContain("Researcher · with sam@example.com");
  expect(getPeople).toHaveBeenCalledTimes(1);
  expect(rs.mocked(getPeople).mock.calls[0]![0].sort()).toEqual(["lee", "sam"]);
  expect(screen.queryByRole("link", { name: "Researcher" })).toBeNull();
});

test("a scheduled chat remains out of recents when open or continued, unless pinned", () => {
  const generated = thread("generated", "Daily report");
  generated.metadata = { deerflow_origin: { kind: "schedule" } };
  generated.values.messages = [
    { type: "human", content: "What about Tuesday?" },
  ];
  const pinned = thread("pin", "Pinned report");
  pinned.metadata = { ...generated.metadata, deerflow_pinned: true };
  state.current = generated.thread_id;
  state.threads = [
    generated,
    pinned,
    thread("destination", "Recurring destination"),
  ];
  show();
  expect(screen.queryByText("Daily report")).toBeNull();
  expect(screen.getByText("Pinned report")).toBeDefined();
  expect(screen.getByText("Recurring destination")).toBeDefined();
  expect(document.querySelector('[aria-current="page"]')).toBeNull();
});
