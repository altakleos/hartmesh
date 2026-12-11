import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  agents: {} as AgentInstancesFeature & { isLoading: boolean },
  spaces: false,
  path: "/workspace/chats",
  notices: { newForMe: 0, ownerless: 0 },
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.agents,
  useSpacesPageVisible: () => state.spaces,
}));
rs.mock("@/core/agent-instances/notices", () => ({
  useSynthNotices: () => state.notices,
}));
rs.mock("@/core/attention/hooks", () => ({
  useAttention: () => ({ data: { counts: { pending: 3, routing: 0 } } }),
}));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useScheduledTaskNotices: () => ({ data: [] }),
}));
rs.mock("next/navigation", () => ({ usePathname: () => state.path }));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

import { SidebarProvider } from "@/components/ui/sidebar";
import { WorkspaceNavChatList } from "@/components/workspace/workspace-nav-chat-list";
import { selectAgentInstances } from "@/core/features/api";
import type { AgentInstancesFeature } from "@/core/features/api";
import { I18nProvider } from "@/core/i18n/context";

function show() {
  return render(
    <I18nProvider initialLocale="en-US">
      <SidebarProvider>
        <WorkspaceNavChatList />
      </SidebarProvider>
    </I18nProvider>,
  );
}
beforeEach(() => {
  state.agents = {
    ...selectAgentInstances(undefined),
    known: true,
    enabled: true,
    execution: "ready",
    synths: { allowed: 10, inUse: 2, perUser: 5, mine: 1 },
    isLoading: false,
  };
  state.spaces = false;
  state.path = "/workspace/chats";
  state.notices = { newForMe: 0, ownerless: 0 };
});
afterEach(cleanup);

test("puts Attention, Chats, Synths, Files and Scheduled tasks in order, and nothing for the two old kinds or custom agents", () => {
  show();
  expect(
    screen.getAllByRole("link").map((link) => link.getAttribute("href")),
  ).toEqual([
    "/workspace/attention",
    "/workspace/chats",
    "/workspace/synths",
    "/workspace/files",
    "/workspace/scheduled-tasks",
  ]);
  expect(screen.queryByText("My assistants")).toBeNull();
  expect(screen.queryByText("AI employees")).toBeNull();
  expect(screen.queryByText("Agents")).toBeNull();
});
test("keeps Synths and Attention reachable while synths are held for another reason", () => {
  state.agents.execution = "unavailable";
  state.agents.reason = "operator-hold";
  show();
  expect(
    screen.getByRole("link", { name: /Synths/ }).getAttribute("href"),
  ).toBe("/workspace/synths");
  expect(
    screen.getAllByText("Synths are not available right now.").length,
  ).toBeGreaterThan(0);
  expect(screen.getByRole("link", { name: /Attention/ })).toBeDefined();
});
test.each(["loading", "unknown", "disabled"])(
  "keeps Attention reachable without a count and greys Synths out when %s",
  (mode) => {
    state.agents.isLoading = mode === "loading";
    state.agents.known = mode !== "unknown";
    if (mode === "disabled") state.agents.enabled = false;
    show();
    expect(screen.queryByRole("link", { name: /Synths/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Attention" })).toBeDefined();
    expect(screen.queryByLabelText("3 waiting for your reply")).toBeNull();
    expect(
      screen
        .getByRole("button", { name: /Synths/ })
        .getAttribute("aria-disabled"),
    ).toBe("true");
  },
);
test.each(["none allowed", "agents-none"])(
  "greys Synths out and says they are not offered: %s",
  (mode) => {
    if (mode === "none allowed") state.agents.synths.allowed = 0;
    else {
      state.agents.execution = "unavailable";
      state.agents.reason = "agents-none";
    }
    state.notices = { newForMe: 2, ownerless: 0 };
    show();
    expect(screen.queryByRole("link", { name: /Synths/ })).toBeNull();
    expect(screen.getByText("Synths are not offered here.")).toBeDefined();
    expect(screen.queryByLabelText("2 new")).toBeNull();
  },
);
test("marks Synths with what is new for the person, and for an administrator with synths without an owner", () => {
  state.notices = { newForMe: 2, ownerless: 0 };
  const view = show();
  expect(screen.getByLabelText("2 new").textContent).toBe("2");
  view.unmount();
  state.notices = { newForMe: 0, ownerless: 1 };
  show();
  expect(screen.getByLabelText("0 new, 1 without an owner").textContent).toBe(
    "1",
  );
});
test("has no mark when there is nothing to tell", () => {
  show();
  expect(screen.queryByLabelText(/new/)).toBeNull();
});
test("gates Spaces separately", () => {
  state.spaces = true;
  const view = show();
  expect(screen.getByRole("link", { name: "Spaces" })).toBeDefined();
  view.unmount();
  state.spaces = false;
  show();
  expect(screen.queryByRole("link", { name: "Spaces" })).toBeNull();
});
