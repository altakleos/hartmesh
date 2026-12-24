import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { cleanup, render, screen, within } from "@testing-library/react";

const state = rs.hoisted(() => ({
  agents: {} as AgentInstancesFeature & { isLoading: boolean },
  spaces: false,
  path: "/workspace/chats",
  notices: { newForMe: 0, ownerless: 0 },
  taskNotices: [] as ScheduledTaskNotice[],
  tasks: false,
  waiting: 5,
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.agents,
  useSpacesPageVisible: () => state.spaces,
}));
rs.mock("@/core/features/hooks", () => ({
  useAgentInstances: () => state.agents,
  useSynthTasks: () => state.tasks,
}));
rs.mock("@/core/agent-instances/notices", () => ({
  useSynthNotices: () => state.notices,
}));
rs.mock("@/core/attention/hooks", () => ({
  useAttention: () => ({ data: { counts: { pending: 3, routing: 0 } } }),
}));
rs.mock("@/core/attention/entries", () => ({
  useAttentionEntries: () => ({
    data: { pages: [{ counts: { pending: state.waiting, answered: 0 } }] },
  }),
}));
rs.mock("@/core/scheduled-tasks/hooks", () => ({
  useScheduledTaskNotices: () => ({ data: state.taskNotices }),
}));
rs.mock("next/navigation", () => ({ usePathname: () => state.path }));
rs.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

import { SidebarProvider } from "@/components/ui/sidebar";
import { WorkspaceNavChatList } from "@/components/workspace/workspace-nav-chat-list";
import { selectAgentInstances } from "@/core/features/api";
import type { AgentInstancesFeature } from "@/core/features/api";
import { I18nProvider } from "@/core/i18n/context";
import type { ScheduledTaskNotice } from "@/core/scheduled-tasks/types";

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
  state.taskNotices = [];
  state.tasks = false;
  state.waiting = 5;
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
test("keeps Synths and Attention reachable without a Synths explanation while paused", () => {
  state.agents.execution = "unavailable";
  state.agents.reason = "operator-hold";
  show();
  expect(
    screen.getByRole("link", { name: /Synths/ }).getAttribute("href"),
  ).toBe("/workspace/synths");
  expect(screen.queryByText("Synths are not available right now.")).toBeNull();
  expect(
    screen.getByRole("link", { name: /Synths/ }).querySelector('[role="img"]'),
  ).toBeNull();
  expect(screen.getByRole("link", { name: /Attention/ })).toBeDefined();
});
test.each(["loading", "unknown", "disabled"])(
  "keeps both entries reachable without a count when %s",
  (mode) => {
    state.agents.isLoading = mode === "loading";
    state.agents.known = mode !== "unknown";
    if (mode === "disabled") state.agents.enabled = false;
    show();
    expect(
      screen.getByRole("link", { name: /Synths/ }).getAttribute("href"),
    ).toBe("/workspace/synths");
    expect(screen.getByRole("link", { name: "Attention" })).toBeDefined();
    expect(screen.queryByLabelText("3 waiting for your reply")).toBeNull();
    expect(
      screen
        .getByRole("link", { name: /Synths/ })
        .getAttribute("aria-disabled"),
    ).toBeNull();
  },
);
test.each(["none allowed", "agents-none"])(
  "opens Synths without a menu explanation when they are not offered: %s",
  (mode) => {
    if (mode === "none allowed") state.agents.synths.allowed = 0;
    else {
      state.agents.execution = "unavailable";
      state.agents.reason = "agents-none";
    }
    state.notices = { newForMe: 2, ownerless: 0 };
    show();
    expect(
      screen.getByRole("link", { name: /Synths/ }).getAttribute("href"),
    ).toBe("/workspace/synths");
    expect(screen.queryByText("Synths are not offered here.")).toBeNull();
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
test.each([
  [false, "3 waiting for your reply", "3"],
  [true, "5 waiting for you", "5"],
])(
  "counts what waits in Attention, tasks switched on: %s",
  (on, label, count) => {
    state.tasks = on;
    show();
    const link = screen.getByRole("link", { name: /Attention/ });
    expect(within(link).getByLabelText(label).textContent).toBe(count);
    expect(within(link).getAllByText(/^\d+$/)).toHaveLength(1);
  },
);
test.each(["nothing waits", "synths are switched off"])(
  "counts nothing in Attention with tasks switched on while %s",
  (why) => {
    state.tasks = true;
    if (why === "nothing waits") state.waiting = 0;
    else state.agents.enabled = false;
    show();
    expect(screen.getByRole("link", { name: "Attention" }).textContent).toBe(
      "Attention",
    );
  },
);
test("has no mark when there is nothing to tell", () => {
  show();
  expect(screen.queryByLabelText(/new/)).toBeNull();
});
test("gates Spaces separately", () => {
  state.spaces = true;
  const view = show();
  // It arrives with the server's answer: last, so that it moves no other.
  expect(screen.getAllByRole("link").at(-1)?.textContent).toBe("Spaces");
  view.unmount();
  state.spaces = false;
  show();
  expect(screen.queryByRole("link", { name: "Spaces" })).toBeNull();
});

test.each([
  [1, 0, "Scheduled tasks: 1 task did not finish"],
  [2, 0, "Scheduled tasks: 2 tasks did not finish"],
  [0, 1, "Scheduled tasks: 1 task was paused"],
  [0, 2, "Scheduled tasks: 2 tasks were paused"],
  [2, 1, "Scheduled tasks: 3 tasks need a look"],
] as const)(
  "marks %i failed and %i paused scheduled tasks",
  (failed, paused, name) => {
    state.taskNotices = Array.from({ length: failed + paused }, (_, index) => ({
      id: `notice-${index}`,
      task_id: `task-${index}`,
      title: "Stock report",
      timezone: "UTC",
      failures: index < failed ? 1 : 0,
      last_failure_at: index < failed ? "2026-11-20T16:00:00Z" : null,
      pause:
        index >= failed
          ? { reason: "schedule_invalid", at: "2026-11-20T16:00:00Z" }
          : undefined,
    }));
    show();
    const link = screen.getByRole("link", { name });
    expect(within(link).getByText(String(failed + paused))).toBeDefined();
    expect(link.querySelector("svg.lucide-triangle-alert")).not.toBeNull();
  },
);

test("shows the plain Scheduled tasks entry with no unread tasks", () => {
  show();
  const link = screen.getByRole("link", { name: "Scheduled tasks" });
  expect(link.textContent).toBe("Scheduled tasks");
  expect(link.querySelector("svg.lucide-triangle-alert")).toBeNull();
});
