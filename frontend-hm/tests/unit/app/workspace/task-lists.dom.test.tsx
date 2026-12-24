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
import type { ReactNode } from "react";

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
    ["bo", "Bo Lind"],
  ]);
  return {
    usePersonName: (id: string) => people.get(id) ?? null,
    usePersonNames: () => people,
    PersonName: () => null,
  };
});
rs.mock("@/components/workspace/instances/area-files", () => ({
  AreaFiles: () => null,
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
import type { SynthTask } from "@/core/synth-tasks/api";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { ownTask, synthTask } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { NOVA, serve, server } from "../../helpers/task-server";

const of = (synth: Partial<SynthTask["synth"]>) => ({
  ...synthTask().synth,
  id: NOVA,
  name: "Nova",
  ...synth,
});
const task = (overrides: Partial<SynthTask> = {}) =>
  synthTask({ synth: of({}), ...overrides });
const work = (overrides: Partial<WorkRecord>): WorkRecord => ({
  ...workRecord(),
  instance_id: NOVA,
  creator_id: "toni",
  attempt: null,
  ...overrides,
});

async function page(query = "", locale?: "zh-CN") {
  window.history.replaceState(null, "", `/workspace/scheduled-tasks${query}`);
  await act(async () => void renderSynth(<ScheduledTasksPage />, locale));
}
async function tab(synth: Partial<SynthDetail> = {}, locale?: "zh-CN") {
  window.history.replaceState(
    null,
    "",
    `/workspace/instances?instance=${NOVA}&tab=work`,
  );
  await act(
    async () =>
      void renderSynth(
        <WorkPanel
          instance={synthDetail({
            id: NOVA,
            name: "Nova",
            owner_id: "toni",
            ...synth,
          })}
          policy={{ review_required: true }}
          canRead
          canActivate
          canStop
          canWrite
          lifecycleOperations={[]}
          lifecyclePending={false}
        />,
        locale,
      ),
  );
}
const colleague = { owner_id: "casey", access: "shared" } as const;
const nobody = { owner_id: null, access: "shared" } as const;

/** Group by group the names of the rows. */
const groups = () =>
  Object.fromEntries(
    screen
      .getAllByRole("heading", { level: 2 })
      .filter((heading) => heading.parentElement?.querySelector("li"))
      .map((heading) => [
        heading.textContent,
        within(heading.closest("section > div, section > section, section")!)
          .getAllByRole("listitem")
          .map((row) => row.querySelector(".font-semibold")?.textContent),
      ]),
  );
const asked = () => nav.fetch.mock.calls.map(([url]) => String(url));

beforeEach(() => serve(nav.fetch));
afterEach(() => {
  cleanSynth();
  rs.clearAllMocks();
});

describe("the scheduled tasks of a person", () => {
  test("are those of the assistant and of their synths, together", async () => {
    server.own = [
      ownTask({ id: "own", title: "Open jobs" }),
      ownTask({ id: "off", title: "Old", status: "paused" }),
    ];
    server.tasks = [
      task({ id: "asks", name: "Letters", state: "question", shared: false }),
      task({
        id: "gone",
        name: "Prices",
        status: "cancelled",
        withdrawn: { by: "toni", at: null },
      }),
    ];
    Object.assign(server, { mine: 1, limit: 20 });
    await page();
    const active = await screen.findByRole("region", { name: "Active" });
    const rows = within(active).getAllByRole("button");
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^LettersNova · every Monday .*Asks a question$/),
      expect.stringMatching(/^Open jobsHartMesh · every Monday .*Next: /),
    ]);
    expect(within(active).getByText("2 of 20")).toBeTruthy();
    const names = (group: string) =>
      within(screen.getByRole("region", { name: group })).getByRole("button")
        .textContent;
    expect(names("Paused")).toMatch(/^Old/);
    expect(names("Finished")).toMatch(/^Prices/);
    expect(
      screen.getByText(
        "Tasks without a set time are on each synth's Tasks tab.",
      ),
    ).toBeTruthy();
  });

  test("are at the limit with both kinds", async () => {
    server.own = [ownTask()];
    server.tasks = [task({ id: "asks" })];
    server.limit = 2;
    await page();
    expect(
      await screen.findByText(
        /^You have 2 active scheduled tasks, .* pause or remove a task/,
      ),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "New scheduled task" }),
    ).toBeNull();
  });

  test.each([
    [
      undefined,
      /or one of your synths does at a time you set/,
      "New scheduled task",
    ],
    ["zh-CN" as const, /或你的某个 Synth 在你设定的时间/, "新建定时任务"],
  ])("without any it says what one is (%s)", async (locale, what, button) => {
    await page("", locale);
    expect(await screen.findByText(what)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: button })).not.toHaveLength(0);
    // Whoever has no synth is not sent to one.
    expect(screen.queryByText(/Tasks tab|标签页中/)).toBeNull();
  });

  test("a synth's leads to its newest piece of work, or to what it says", async () => {
    const piece = "c".repeat(32);
    server.tasks = [
      task({ name: "Shelves", work_id: piece }),
      task({ id: "new", name: "Prices", work_id: null }),
    ];
    await page();
    const press = (name: RegExp) =>
      fireEvent.click(screen.getByRole("button", { name }));
    await screen.findByRole("button", { name: /^Shelves/ });
    press(/^Shelves/);
    expect(nav.push).toHaveBeenLastCalledWith(
      `/workspace/instances?instance=${NOVA}&tab=work&work=${piece}`,
    );
    press(/^Prices/);
    expect(nav.push).toHaveBeenLastCalledWith(
      "/workspace/scheduled-tasks?task=new&edit=1",
    );
  });

  test("those of one conversation stay the assistant's", async () => {
    server.tasks = [task()];
    await page("?conversation=chat-1");
    expect(asked().some((url) => url.includes("chat-1"))).toBe(true);
    expect(screen.queryByText("Count the shelves")).toBeNull();
  });
});

describe("the tasks of a synth", () => {
  const some = () => {
    const once = { schedule_type: "once", next_run_at: null } as const;
    server.tasks = [
      task({ id: "1", name: "Every Monday" }),
      task({ id: "2", name: "Asks", state: "question" }),
      task({
        id: "3",
        name: "Friday, done",
        ...once,
        status: "completed",
        // Its time came before the other one ended, and it took longer.
        last: { id: "3", key: "3", at: "2026-12-08T08:00:00Z", state: "done" },
        ended_at: "2026-12-12T08:00:00Z",
      }),
    ];
    server.works = [
      work({ id: "4", objective: "Not started", creator_id: "bo" }),
      work({
        id: "5",
        objective: "Older",
        status: "cancelled",
        withdrawn_at: "2026-12-10T08:00:00Z",
      }),
      work({
        id: "6",
        objective: "To review",
        status: "submitted",
        creator_id: "casey",
      }),
    ];
  };

  test("stand once each in four groups", async () => {
    some();
    await tab();
    await screen.findByText("Every Monday");
    expect(groups()).toEqual({
      "Waiting for you 2": ["Asks", "To review"],
      "Scheduled 1": ["Every Monday"],
      "Open 1": ["Not started"],
      "Done 2": ["Friday, done", "Older"],
    });
    expect(screen.getByText("Given by Bo Lind")).toBeTruthy();
    expect(screen.getByRole("button", { name: "New task" })).toBeTruthy();
  });

  test("say to a colleague whom they wait for", async () => {
    some();
    await tab(colleague);
    await screen.findByText("Every Monday");
    expect(Object.keys(groups())[0]).toBe("Waiting for Casey Hall 2");
    const row = (name: RegExp) =>
      screen.getByRole("button", { name }).textContent;
    expect(row(/^Asks/)).toMatch(/Waiting for Casey Hall$/);
    expect(row(/^To review/)).toMatch(/Waiting for Casey Hall to review/);
  });

  test.each([
    [{}, "now or at times you set."],
    [colleague, "now or at times Casey Hall sets."],
    [nobody, "does on its own and reports on."],
  ])("without any it says what a task is: %o", async (synth, end) => {
    await tab(synth);
    expect(await screen.findByText("No tasks yet.")).toBeTruthy();
    expect(screen.getByText(/^A task is a piece/).textContent).toContain(end);
  });

  test("cannot start while the synth is paused", async () => {
    await tab({ status: "suspended" });
    expect(
      await screen.findByText(
        "Nova is paused. Its tasks cannot start until you resume it.",
      ),
    ).toBeTruthy();
  });

  test("shows older ones of both kinds in the order they ended", async () => {
    const day = (value: number) =>
      new Date(Date.UTC(2026, 10, 30 - value)).toISOString();
    server.tasks = [1, 3, 7, 15].map((value) =>
      task({
        id: `t${value}`,
        work_id: `p${value}`,
        name: `Day ${value}`,
        schedule_type: "once",
        status: "completed",
        next_run_at: null,
        last: { id: "x", key: "x", at: day(25 - value), state: "done" },
        ended_at: day(value),
      }),
    );
    server.works = [2, 4, 5, 6, 8, 9, 10].map((value) =>
      work({
        id: `w${value}`,
        objective: `Day ${value}`,
        status: "cancelled",
        withdrawn_at: day(value),
      }),
    );
    await tab();
    const names = (count: number) =>
      Array.from({ length: count }, (_, index) => `Day ${index + 1}`);
    await waitFor(() => expect(groups()["Done 11"]).toEqual(names(5)));
    fireEvent.click(
      screen.getByRole("button", { name: "Show older (6 more)" }),
    );
    await waitFor(() => expect(groups()["Done 11"]).toEqual(names(10)));
    fireEvent.click(
      screen.getByRole("button", { name: "Show older (1 more)" }),
    );
    await waitFor(() =>
      expect(groups()["Done 11"]).toEqual([...names(10), "Day 15"]),
    );
    expect(document.activeElement?.textContent).toMatch(/^Day 15/);
  });
});
