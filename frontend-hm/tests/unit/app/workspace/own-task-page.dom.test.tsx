import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, screen, within } from "@testing-library/react";

const nav = rs.hoisted(() => ({
  push: rs.fn(),
  replace: rs.fn(),
  fetch: rs.fn(),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  useSearchParams: () => new URLSearchParams(location.search),
  usePathname: () => location.pathname,
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "toni",
      email: "toni@example.com",
      system_role: "user",
      permissions: ["agents:read", "agents:write", "runs:create"],
    },
    logout: rs.fn(),
  }),
}));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({
    data: { metadata: {} },
    isPending: false,
    isError: false,
  }),
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
}));
rs.mock("@/components/ui/sidebar", () => ({
  useSidebar: () => ({ isMobile: false }),
  SidebarTrigger: () => null,
}));

import ScheduledTasksPage from "@/app/workspace/scheduled-tasks/page";
import type {
  ScheduledTask,
  ScheduledTaskRun,
} from "@/core/scheduled-tasks/types";

import { ownTask } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { serve, server } from "../../helpers/task-server";

const at = (day: number) => `2026-12-${day}T15:00:00Z`;
const run = (
  day: number,
  overrides: Partial<ScheduledTaskRun> = {},
): ScheduledTaskRun => ({
  id: `run-${day}`,
  task_id: "count",
  thread_id: `chat-${day}`,
  run_id: `run-${day}`,
  summary: `${day} shelves are full.`,
  scheduled_for: at(day),
  trigger: "scheduled",
  status: "success",
  error: null,
  attempt_count: 1,
  started_at: at(day),
  finished_at: at(day),
  created_at: at(day),
  ...overrides,
});

async function open(
  runs: ScheduledTaskRun[],
  task: Partial<ScheduledTask> = {},
  locale?: "zh-CN",
) {
  const [newest] = runs;
  server.own = [
    ownTask({
      last_run_at: newest?.started_at ?? null,
      last_thread_id: newest?.thread_id ?? null,
      run_count: runs.length,
      ...task,
    }),
  ];
  server.runs = runs;
  window.history.replaceState(
    null,
    "",
    "/workspace/scheduled-tasks?task=count",
  );
  await act(async () => void renderSynth(<ScheduledTasksPage />, locale));
  return screen.findByTestId("scheduled-task-detail");
}
const headings = (page: HTMLElement) =>
  within(page)
    .getAllByRole("heading")
    .map((heading) => heading.textContent);
const conversations = (page: HTMLElement) =>
  within(page)
    .queryAllByRole("link", { name: /^(Open the conversation|打开对话)$/ })
    .map((link) => link.getAttribute("href"));

beforeEach(() => serve(nav.fetch));
afterEach(cleanSynth);

test("a task without a synth says who does it, and shows its last answer before the task", async () => {
  const page = await open([run(21), run(14)], {
    done_when: "Every shelf has a number.",
  });
  await within(page).findByText("21 shelves are full.", { selector: "p" });
  expect(page.textContent).toContain("HartMesh · Made Dec 1");
  expect(headings(page)).toEqual([
    "Count the shelves",
    "HartMesh reports",
    "History",
    "What it does",
    "Done when",
    "When",
    "Where it answers",
  ]);
  expect(conversations(page)).toEqual(["/workspace/chats/chat-21"]);
});

test("so it does in Chinese", async () => {
  const page = await open([run(21)], {}, "zh-CN");
  await within(page).findByText("21 shelves are full.", { selector: "p" });
  expect(page.textContent).toContain("HartMesh · 12月1日创建");
  expect(conversations(page)).toEqual(["/workspace/chats/chat-21"]);
});

test("while it works again, both conversations can be opened", async () => {
  const page = await open(
    [run(28, { status: "running", summary: null, finished_at: null }), run(21)],
    { status: "running", active_run_status: "running" },
  );
  await within(page).findByText("21 shelves are full.", { selector: "p" });
  expect(conversations(page)).toEqual([
    "/workspace/chats/chat-28",
    "/workspace/chats/chat-21",
  ]);
});

test("an older answer is not shown as what came of a failure", async () => {
  const page = await open(
    [run(28, { status: "failed", summary: null, error: "x" }), run(21)],
    {
      last_error: "x",
      latest_scheduled_run: {
        status: "failed",
        error: "x",
        finished_at: at(28),
      },
    },
  );
  await within(page).findByRole("button", { name: "Run now" });
  expect(headings(page)).not.toContain("HartMesh reports");
  expect(conversations(page)).toEqual(["/workspace/chats/chat-28"]);
});

test("one that failed at its only time can run now or be scheduled again", async () => {
  const page = await open([run(21, { status: "failed", error: "x" })], {
    schedule_type: "once",
    schedule_spec: { run_at: at(21) },
    status: "failed",
    next_run_at: null,
    last_error: "x",
  });
  for (const name of ["Run now", "Schedule it again"])
    expect(await within(page).findByRole("button", { name })).toBeTruthy();
});
