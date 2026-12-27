import {
  afterEach,
  beforeEach,
  describe,
  expect,
  rs,
  test,
} from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useLayoutEffect, useState, type ReactNode } from "react";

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
      permissions: ["agents:read", "agents:write", "runs:create"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => {
  const people = new Map([
    ["casey", "Casey Hall"],
    ["toni", "you"],
  ]);
  return {
    usePersonName: (id: string) => people.get(id) ?? null,
    usePersonNames: () => people,
    PersonName: () => null,
  };
});
rs.mock("@/components/workspace/instances/area-files", () => ({
  AreaFiles: () => "the files of it",
}));
rs.mock("@/core/threads/hooks", () => ({
  useThreadMetadata: () => ({ data: null }),
}));
rs.mock("@/components/ui/sidebar", () => ({ SidebarTrigger: () => null }));
rs.mock("@/components/workspace/scheduled-task-notices", () => ({
  useScheduledTaskListHeading: () => undefined,
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: ReactNode }) => children,
  WorkspaceBody: ({ children }: { children: ReactNode }) => children,
  WorkspaceHeader: () => null,
}));

import ScheduledTasksPage from "@/app/workspace/scheduled-tasks/page";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { SynthDetail } from "@/core/agent-instances/synths";
import type { TaskTime } from "@/core/synth-tasks/api";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { synthTaskDetail, taskTime } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { NOVA, serve, server } from "../../helpers/task-server";

const at = (day: number, hour = 8) =>
  new Date(Date.UTC(2026, 10, day, hour)).toISOString();
const id = (day: number) => `time-${day}`;
const piece = (day: number) => String(day).padStart(32, "0");

/** One of them ended on that day of November. */
const time = (day: number, overrides: Partial<TaskTime> = {}): TaskTime =>
  taskTime({
    id: id(day),
    at: at(day),
    state: "result",
    result: `${day} shelves are full.\n\nMore about them.`,
    work_id: piece(day),
    ...overrides,
  });
const none = { result: null, work_id: null };
const skipped = (
  reason: string,
  rest: Partial<NonNullable<TaskTime["skipped"]>> = {},
) => ({
  ...none,
  state: "skipped",
  skipped: {
    reason,
    count: 1,
    first_at: at(9),
    last_at: at(9),
    work_id: piece(2),
    held_at: at(2),
    ...rest,
  },
});

function work(day: number, overrides: Partial<WorkRecord> = {}): WorkRecord {
  return {
    ...workRecord(),
    id: piece(day),
    instance_id: NOVA,
    creator_id: "toni",
    objective: "Count the shelves",
    review_required: false,
    status: "completed",
    review_state: "reported",
    outcome: {
      id: "e".repeat(32),
      statement: `All of day ${day} are counted.`,
      evidence_revision: 1,
      sources: [],
    },
    attempt: {
      ...workRecord().attempt!,
      status: "succeeded",
      started_at: at(day),
      conversation_readable: true,
      thread_id: `chat-${day}`,
    },
    ...overrides,
  };
}

function given(earlier: TaskTime[], owner = "toni") {
  server.synths = [
    synthDetail({
      id: NOVA,
      name: "Nova",
      owner_id: owner,
      access: owner === "toni" ? "owner" : "shared",
    }),
  ];
  server.works = [work(28), work(14), work(7)];
  server.earlier = earlier;
  server.timed = synthTaskDetail({
    name: "Shelves",
    synth: { id: NOVA, name: "Nova", status: "active", owner_id: owner },
    timezone: "UTC",
    state: "result",
    last: time(28),
    work_id: piece(28),
    piece: work(28),
    acts: owner === "toni" ? ["change", "withdraw", "pause", "run"] : [],
  });
}

function Follow({ children }: { children: () => ReactNode }) {
  const [, again] = useState(0);
  useLayoutEffect(() => {
    const pushState = window.history.pushState.bind(window.history);
    const replaceState = window.history.replaceState.bind(window.history);
    const follow =
      (write: History["pushState"]): History["pushState"] =>
      (...call) => {
        write(...call);
        again((n) => n + 1);
      };
    window.history.pushState = follow(pushState);
    window.history.replaceState = follow(replaceState);
    const popped = () => again((n) => n + 1);
    window.addEventListener("popstate", popped);
    return () => {
      window.history.pushState = pushState;
      window.history.replaceState = replaceState;
      window.removeEventListener("popstate", popped);
    };
  }, []);
  return children();
}
async function open(query = "?task=count", locale?: "zh-CN") {
  window.history.replaceState(null, "", `/workspace/scheduled-tasks${query}`);
  await act(
    async () =>
      void renderSynth(<Follow>{() => <ScheduledTasksPage />}</Follow>, locale),
  );
}
const list = async (name = "Earlier") =>
  within(await screen.findByRole("region", { name }));
const rows = async (name?: string) =>
  (await list(name)).getAllByRole("listitem").map((row) => row.textContent);

// After the last sample day below, and in their year, so that no date carries one.
beforeEach(() => {
  rs.useFakeTimers({ toFake: ["Date"] });
  rs.setSystemTime(new Date("2026-12-31T15:00:00Z"));
  serve(nav.fetch);
  nav.push.mockReset();
  nav.replace.mockReset();
});
afterEach(() => {
  cleanSynth();
  rs.useRealTimers();
});

describe("the times before", () => {
  test("stand between the newest work and the task, and not without one", async () => {
    given([time(14)]);
    await open();
    await list();
    const page = screen.getByTestId("synth-task-page").textContent;
    const order = ["All of day 28", "Earlier", "The taskCount"].map((words) =>
      page.indexOf(words),
    );
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(order[0]).toBeGreaterThan(-1);
    cleanSynth();
    given([]);
    await open();
    await screen.findByText("The task");
    expect(screen.queryByText("Earlier")).toBeNull();
  });

  const ways: [string, Partial<TaskTime>, string, string][] = [
    [
      "a result",
      {},
      "Done. 14 shelves are full.",
      "已完成。14 shelves are full.",
    ],
    [
      "somebody started it",
      { pressed_by: "casey" },
      "Done · started by Casey Hall. 14 shelves are full.",
      "已完成 · 由 Casey Hall 启动。14 shelves are full.",
    ],
    ["an error", { ...none, state: "error" }, "Did not finish", "未完成"],
    ["a limit", { ...none, state: "time_limit" }, "Did not finish", "未完成"],
    ["no report", { ...none, state: "no_report" }, "Did not finish", "未完成"],
    ["a pause", { ...none, state: "paused" }, "Did not finish", "未完成"],
    ["a stop", { ...none, state: "stopped" }, "Stopped", "已停止"],
    [
      "a question",
      { ...none, state: "question" },
      "Asked a question",
      "提出了问题",
    ],
    [
      "one that waits",
      skipped("question"),
      "Skipped: the question from Monday, Nov 2 was still open.",
      "已跳过：11月2日星期一的问题仍未回答。",
    ],
    [
      "one nobody resumed",
      skipped("answered"),
      "Skipped: the work from Monday, Nov 2 was not resumed.",
      "已跳过：11月2日星期一的工作尚未恢复执行。",
    ],
    [
      "a paused synth",
      skipped("synth_paused", { work_id: null, held_at: undefined }),
      "Skipped: Nova was paused.",
      "已跳过：Nova 已暂停。",
    ],
    [
      "work that went on",
      skipped("working"),
      "Skipped: Nova was still working.",
      "已跳过：Nova 仍在工作。",
    ],
    [
      "many of them",
      skipped("changes", { count: 3 }),
      "Skipped 3 times, the last on Monday, Nov 9: the work from Monday, Nov 2 was not resumed.",
      "已跳过 3 次，最近一次为11月9日星期一：11月2日星期一的工作尚未恢复执行。",
    ],
  ];
  test.each(ways)("tell %s", async (_name, overrides, english, chinese) => {
    given([time(14, overrides)]);
    await open();
    expect((await rows())[0]).toContain(english);
    cleanSynth();
    await open(undefined, "zh-CN");
    expect((await rows("更早"))[0]).toContain(chinese);
  });

  test("come twenty at a time, and the focus goes on with the next", async () => {
    given(
      Array.from({ length: 45 }, (_, index) =>
        time(45 - index, { id: `n-${index}` }),
      ),
    );
    await open();
    expect(await rows()).toHaveLength(20);
    fireEvent.click(await screen.findByRole("button", { name: "Show older" }));
    await waitFor(async () => expect(await rows()).toHaveLength(40));
    await waitFor(() =>
      expect(document.activeElement?.textContent).toContain("25 shelves"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Show older" }));
    await waitFor(async () => expect(await rows()).toHaveLength(45));
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  test("the focus stays on the button when the next ones do not come", async () => {
    given(
      Array.from({ length: 25 }, (_, index) =>
        time(25 - index, { id: `n-${index}` }),
      ),
    );
    let fail!: () => void;
    let asked = 0;
    const answer = nav.fetch.getMockImplementation()!;
    nav.fetch.mockImplementation((url: string, init?: RequestInit) => {
      if (!url.includes("cursor=")) return answer(url, init) as unknown;
      asked++;
      return new Promise((_, reject) => {
        fail = () => reject(new TypeError("offline"));
      });
    });
    await open();
    const older = await screen.findByRole("button", { name: "Show older" });
    older.focus();
    fireEvent.click(older);
    await waitFor(() =>
      expect(older.getAttribute("aria-disabled")).toBe("true"),
    );
    // A disabled one would let go of the focus.
    expect(older).toHaveProperty("disabled", false);
    fireEvent.click(older);
    expect(asked).toBe(1);
    await act(async () => fail());
    await waitFor(() => expect(older.textContent).toBe("Try again"));
    expect(document.activeElement).toBe(older);
  });
});

describe("one of them", () => {
  test("is read by itself, and Back leads to its row", async () => {
    given([time(14), time(7, { ...none, state: "could_not_start" })]);
    await open();
    const all = await list();
    // Nothing was worked on then, so there is nothing to open.
    expect(all.getAllByRole("button")).toHaveLength(1);
    fireEvent.click(all.getByRole("button", { name: /Nov 14/ }));
    const heading = await screen.findByRole("heading", {
      name: "Saturday, Nov 14 at 8:00 AM",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(location.search).toBe(`?task=count&time=${id(14)}`);
    expect(await screen.findByText("All of day 14 are counted.")).toBeTruthy();
    // The page waits behind it, so that nothing typed there is lost.
    expect(
      screen.getByText("All of day 28 are counted.").closest("[hidden]"),
    ).not.toBeNull();
    expect(heading.nextElementSibling?.textContent).toBe("Shelves · Nova");
    fireEvent.click(screen.getAllByRole("button", { name: "Task" })[0]!);
    await waitFor(() =>
      expect(document.activeElement?.textContent).toContain("Nov 14"),
    );
    expect(location.search).toBe("?task=count");
  });

  test("offers its files, conversation and history, and no act", async () => {
    given([time(14)]);
    await open(`?task=count&time=${id(14)}`);
    await screen.findByText("All of day 14 are counted.");
    const page = within(screen.getByTestId("synth-task-page"));
    expect(page.getByText(/the files of it/)).toBeTruthy();
    expect(
      page.getByRole("link", { name: /conversation/ }).getAttribute("href"),
    ).toContain("chat-14");
    expect(page.getAllByRole("button").map((b) => b.textContent)).toEqual([
      "History",
    ]);
    fireEvent.click(page.getByRole("button", { name: "History" }));
    expect(location.search).toBe(
      `?task=count&time=${id(14)}&assignment=history`,
    );
  });

  test("tells how it failed, but not that it can go on", async () => {
    given([time(14, { ...none, work_id: piece(14), state: "error" })]);
    server.works = [
      work(28),
      work(14, {
        status: "open",
        review_state: "none",
        outcome: null,
        attempt: { ...work(14).attempt!, status: "failed" },
      }),
    ];
    await open(`?task=count&time=${id(14)}`);
    expect(
      await screen.findByText(/It did not finish Saturday, Nov 14/),
    ).toBeTruthy();
    expect(screen.queryByText(/runs again/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Resume/ })).toBeNull();
  });

  test("that is the newest, or none, shows the task instead", async () => {
    given([time(14)]);
    await open(`?task=count&time=unknown&from=${NOVA}`);
    await screen.findByText("All of day 28 are counted.");
    expect(location.search).toBe(`?task=count&from=${NOVA}`);
  });
});

describe("an assignment opened where it used to be read", () => {
  const visit = (day: number, task?: WorkRecord["task"]) => {
    given([time(14)]);
    server.works = [work(28), work(14)].map((record) =>
      record.id === piece(day) ? { ...record, task } : record,
    );
    return act(
      async () =>
        void renderSynth(
          <WorkPanel
            instance={server.synths[0] as SynthDetail}
            canRead
            canWrite
            initialWork={piece(day)}
            lifecyclePending={false}
          />,
        ),
    );
  };
  test("leads to the task it belongs to", async () => {
    await visit(28, { id: "count", time: null });
    await waitFor(() =>
      expect(nav.replace).toHaveBeenCalledWith(
        `/workspace/scheduled-tasks?task=count&from=${NOVA}`,
      ),
    );
  });
  test("or to its earlier time", async () => {
    await visit(14, { id: "count", time: id(14) });
    await waitFor(() =>
      expect(nav.replace).toHaveBeenCalledWith(
        `/workspace/scheduled-tasks?task=count&from=${NOVA}&time=${id(14)}`,
      ),
    );
  });
  test("stays where no task made it", async () => {
    await visit(14);
    await screen.findByText("All of day 14 are counted.");
    expect(nav.replace).not.toHaveBeenCalled();
  });
});
