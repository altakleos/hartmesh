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
      permissions: [
        "agents:read",
        "agents:write",
        "runs:create",
        "runs:cancel",
      ],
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
import type { OthersTask, SynthTask } from "@/core/synth-tasks/api";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { ownTask, synthTask, taskTime } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { json, NOVA, serve, server } from "../../helpers/task-server";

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
async function tab(
  synth: Partial<SynthDetail> = {},
  locale?: "zh-CN",
  chosen?: string,
) {
  window.history.replaceState(
    null,
    "",
    `/workspace/instances?instance=${NOVA}&tab=work`,
  );
  let view: ReturnType<typeof renderSynth>;
  await act(
    async () =>
      void (view = renderSynth(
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
          initialWork={chosen}
        />,
        locale,
      )),
  );
  return view!;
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

  test("a synth's leads to its own page, whether or not it ran", async () => {
    server.tasks = [
      task({ name: "Shelves" }),
      task({ id: "new", name: "Prices", work_id: null }),
    ];
    await page();
    const press = (name: RegExp) =>
      fireEvent.click(screen.getByRole("button", { name }));
    await screen.findByRole("button", { name: /^Shelves/ });
    press(/^Shelves/);
    expect(location.search).toBe("?task=count");
    press(/^Prices/);
    expect(location.search).toBe("?task=new");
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
        last: taskTime({ at: "2026-12-08T08:00:00Z" }),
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

  test("name whoever each waits for, once it is known whose they are", async () => {
    const asks = (id: string, objective: string, more: Partial<WorkRecord>) =>
      work({
        id,
        objective,
        status: "blocked",
        human_input_request_id: id,
        blocker: { id, revision: 1, kind: "information", question: "Which?" },
        ...more,
      });
    const older = { human_input_request_id: null };
    const mine = {
      creator_id: "toni",
      giver_id: "toni",
      mine: "giver",
    } as const;
    const theirs = {
      creator_id: "bo",
      giver_id: "bo",
      mine: null,
      open_to_everyone: true,
    } as const;
    server.tasks = [
      task({
        id: "0",
        name: "Timed",
        state: "question",
        mine: null,
        open_to_everyone: true,
        synth: of(colleague),
      }),
    ];
    server.works = [
      asks("1", "Mine", { ...mine, open_to_everyone: false }),
      asks("2", "Theirs", theirs),
      asks("3", "Theirs, older", { ...theirs, ...older }),
      work({
        id: "4",
        objective: "Their result",
        status: "submitted",
        ...theirs,
      }),
    ];
    await tab(colleague);
    await screen.findByText("Their result");
    expect(groups()).toEqual({
      "Waiting for you 3": ["Timed", "Mine", "Theirs"],
      "Waiting for Bo Lind 2": ["Theirs, older", "Their result"],
    });
    const row = (name: RegExp) =>
      screen.getByRole("button", { name }).textContent;
    expect(row(/^Timed/)).toMatch(/Asks a question$/);
    expect(row(/^Mine/)).toMatch(/Asks a question/);
    expect(row(/^Theirs, older/)).toMatch(/Waiting for Bo Lind/);
    expect(row(/^Their result/)).toMatch(/Waiting for Bo Lind to review/);
  });

  test("give the synth's owner the older questions, and name whoever took the giver's place", async () => {
    const theirs = {
      creator_id: "bo",
      giver_id: "bo",
      mine: null,
      open_to_everyone: true,
    } as const;
    const older = work({
      id: "1",
      objective: "Older",
      status: "blocked",
      human_input_request_id: null,
      blocker: {
        id: "1",
        revision: 1,
        kind: "information",
        question: "Which?",
      },
      ...theirs,
      holder_id: "bo",
    });
    const result = (id: string, holder_id: string | null) =>
      work({
        id,
        objective: `Result ${id}`,
        status: "submitted",
        ...theirs,
        holder_id,
      });
    server.works = [older, result("2", "bo")];
    await tab();
    await screen.findByText("Result 2");
    expect(groups()).toEqual({
      "Waiting for you 1": ["Older"],
      "Waiting for Bo Lind 1": ["Result 2"],
    });
    cleanSynth();

    // Bo's account is off, or only the access to the synth is gone.
    server.works = [result("3", "casey"), result("4", null)];
    await tab(colleague);
    await screen.findByText("Result 4");
    expect(groups()).toEqual({
      "Waiting for Casey Hall 1": ["Result 3"],
      "Waiting for Bo Lind 1": ["Result 4"],
    });
    cleanSynth();

    await tab(nobody);
    await screen.findByText("Result 4");
    expect(groups()["Waiting for an owner 1"]).toEqual(["Result 4"]);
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
        last: taskTime({ at: day(25 - value) }),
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

  test.each([
    ["its owner", {}],
    ["a colleague", colleague],
  ])(
    "go from the list of %s when they are closed, however far back they are",
    async (_reader, synth) => {
      const ended = (value: number) =>
        work({
          id: `w${value}`,
          objective: `Day ${value}`,
          status: "completed",
          review_state: "accepted",
          open_to_everyone: true,
          mine: null,
          updated_at: new Date(Date.UTC(2026, 10, 30 - value)).toISOString(),
        });
      const all = Array.from({ length: 14 }, (_, index) => ended(index + 1));
      const shown = () =>
        Object.entries(groups())
          .filter(([group]) => group.startsWith("Done"))
          .flatMap(([, rows]) => rows);
      const days = (...values: number[]) =>
        values.map((value) => `Day ${value}`);
      server.works = all;
      const { client } = await tab(synth);
      const again = () => act(async () => void (await client.refetchQueries()));
      await waitFor(() => expect(shown()).toEqual(days(1, 2, 3, 4, 5)));
      fireEvent.click(
        screen.getByRole("button", { name: "Show older (9 more)" }),
      );
      await waitFor(() => expect(shown()).toHaveLength(10));

      // The giver closes one on the first page and one that was loaded later.
      server.works = all.filter(({ id }) => !["w2", "w8"].includes(id));
      await again();
      await waitFor(() =>
        expect(shown()).toEqual(days(1, 3, 4, 5, 6, 7, 9, 10, 11, 12)),
      );

      // A new one comes in and pushes none out, and what is left can be loaded.
      server.works = [ended(0), ...server.works];
      await again();
      await waitFor(() =>
        expect(shown()).toEqual(days(0, 1, 3, 4, 5, 6, 7, 9, 10, 11, 12)),
      );
      fireEvent.click(
        screen.getByRole("button", { name: "Show older (2 more)" }),
      );
      await waitFor(() =>
        expect(shown()).toEqual(
          days(0, 1, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14),
        ),
      );

      server.works = [];
      await again();
      await waitFor(() => expect(shown()).toEqual([]));
    },
  );

  test("keep what was loaded while the list was read again", async () => {
    server.works = Array.from({ length: 8 }, (_, index) =>
      work({
        id: `w${index}`,
        objective: `Day ${index}`,
        status: "cancelled",
        withdrawn_at: new Date(Date.UTC(2026, 10, 30 - index)).toISOString(),
      }),
    );
    const { client } = await tab();
    const older = await screen.findByRole("button", {
      name: "Show older (3 more)",
    });
    const answer = nav.fetch.getMockImplementation()!;
    let release = () => undefined as void;
    const held = new Promise<void>((done) => (release = done));
    nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
      const response = (await answer(url, init)) as Response;
      if (url.includes("state=finished") && !url.includes("cursor")) await held;
      return response;
    });
    act(() => void client.refetchQueries());
    fireEvent.click(older);
    await waitFor(() => expect(Object.values(groups()).flat()).toHaveLength(8));
    await act(async () => release());
    await act(async () => new Promise((done) => setTimeout(done, 50)));
    expect(Object.values(groups()).flat()).toHaveLength(8);
  });
});

describe("other people's closed tasks", () => {
  const id = "e".repeat(32);
  const day = (ago: number) =>
    new Date(Date.now() - ago * 86_400_000).toISOString();
  const other = (overrides: Partial<OthersTask> = {}): OthersTask => ({
    id,
    giver_id: "bo",
    given_at: day(1),
    state: "waiting",
    at: day(1),
    attempt: ["working", "starting"].includes(overrides.state ?? "")
      ? "first"
      : null,
    ...overrides,
  });
  const clock = (value: string, locale: string) =>
    new Date(value).toLocaleTimeString(locale, { timeStyle: "short" });
  const box = () => screen.getByTestId("others-task").textContent;

  test("stand before what is done, and say no more than whose they are and how they stand", async () => {
    server.tasks = [task({ id: "1", name: "Every Monday" })];
    server.works = [
      work({
        id: "2",
        objective: "Older",
        status: "cancelled",
        withdrawn_at: "2026-12-10T08:00:00Z",
      }),
    ];
    server.others = [other()];
    await tab();
    await screen.findByText("Bo Lind's task");
    expect(Object.entries(groups())).toEqual([
      ["Scheduled 1", ["Every Monday"]],
      ["Other people's tasks 1", ["Bo Lind's task"]],
      ["Done 1", ["Older"]],
    ]);
  });

  test("are not called no tasks where there are only those", async () => {
    server.others = [other()];
    await tab();
    await screen.findByText("Bo Lind's task");
    expect(Object.keys(groups())).toEqual(["Other people's tasks 1"]);
    expect(screen.queryByText("No tasks yet.")).toBeNull();
  });

  test("are not even asked for by somebody else, who reads what is missing", async () => {
    server.others = [other()];
    server.works = [work({ id: "4", objective: "Not started" })];
    await tab(colleague);
    await screen.findByText("Not started");
    const line = screen.getByText(
      "You see your own tasks, and those that are open to everyone.",
    );
    expect(screen.getByText("Not started").compareDocumentPosition(line)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(asked().some((url) => url.includes("others"))).toBe(false);
    cleanSynth();

    server.works = [];
    await tab(colleague, "zh-CN");
    expect(
      await screen.findByText("这里显示你自己的任务，以及对所有人开放的任务。"),
    ).toBeTruthy();
    cleanSynth();

    server.others = [];
    await tab();
    await screen.findByText("No tasks yet.");
    expect(screen.queryByText(/^You see your own tasks/)).toBeNull();
  });

  const since = day(0);
  test.each<[Partial<OthersTask>, string, string]>([
    [
      { state: "working", at: since },
      `Working since ${clock(since, "en-US")}`,
      `从 ${clock(since, "zh-CN")} 开始工作`,
    ],
    [{ state: "starting", at: null }, "Waiting to start", "等待开始"],
    [{ state: "not-started", at: null }, "Waiting to start", "等待开始"],
    [
      { state: "waiting" },
      "Waiting for Bo Lind since yesterday",
      "自昨天起等待 Bo Lind",
    ],
    [{ state: "did-not-finish" }, "Did not finish yesterday", "昨天未完成"],
    [{ state: "did-not-finish", at: null }, "Did not finish", "未完成"],
    [
      { state: "not-resumed" },
      "Not resumed since yesterday",
      "自昨天起未恢复执行",
    ],
    [{ state: "stopping", at: null }, "Stopping", "正在停止"],
  ])("%o in a row and on its page", async (overrides, english, chinese) => {
    server.others = [other(overrides)];
    const inAttention = ["waiting", "did-not-finish"].includes(
      overrides.state!,
    );
    const stopping = overrides.state === "stopping";
    await tab({}, undefined, id);
    const row = await screen.findByRole("button", { name: /^Bo Lind's task/ });
    expect(row.textContent).toBe(`Bo Lind's task${english}`);
    expect(
      screen.getByRole("heading", { name: "Bo Lind's task" }),
    ).toBeTruthy();
    expect(screen.getByText("Nova · Given yesterday")).toBeTruthy();
    expect(box()).toBe(
      (stopping
        ? "Stopping Nova. This can take up to a minute."
        : `${english}.`) +
        (inAttention
          ? "Only Bo Lind can open this task, and finds this in Attention."
          : "Only Bo Lind can open this task."),
    );
    expect(!!screen.queryByRole("button", { name: "Stop" })).toBe(
      ["working", "starting"].includes(overrides.state!),
    );
    cleanSynth();

    await tab({}, "zh-CN", id);
    const line = await screen.findByRole("button", { name: /^Bo Lind 的任务/ });
    expect(line.textContent).toBe(`Bo Lind 的任务${chinese}`);
    expect(screen.getByText("Nova · 昨天安排")).toBeTruthy();
    expect(box()).toContain(
      inAttention
        ? "只有 Bo Lind 能打开此任务，并会在“关注事项”中看到。"
        : "只有 Bo Lind 能打开此任务。",
    );
    expect(screen.queryByText(/\{|undefined|Invalid/)).toBeNull();
  });

  test("take the place of the words when the giver closes one that is being read", async () => {
    const said = work({ id, objective: "Read the lease", mine: null });
    server.works = [said];
    server.events = [
      {
        id: "1",
        revision: 1,
        action: "progress",
        actor_id: "bo",
        created_at: day(1),
        record: { ...said, progress: "Half of the lease is read" },
      },
    ];
    const { client } = await tab({}, undefined, id);
    await screen.findByRole("heading", { name: "Read the lease" });
    server.works = [];
    server.others = [other()];
    await act(async () => void (await client.refetchQueries()));
    expect(
      await screen.findByRole("heading", { name: "Bo Lind's task" }),
    ).toBeTruthy();
    expect(screen.queryByText("Read the lease")).toBeNull();
    const kept = () =>
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((query) => query.state.data),
      );
    await waitFor(() => expect(kept()).not.toContain("the lease"));
    // The server said already that it is not for them.
    const reads = () =>
      asked().filter((url) => url.endsWith(`/work/${id}`)).length;
    const before = reads();
    await act(async () => new Promise((done) => setTimeout(done, 3300)));
    expect(reads()).toBe(before);
  });

  test("can be stopped by the owner, who learns who can go on", async () => {
    server.others = [other({ state: "working", at: since })];
    server.answers = [
      new Error("offline"),
      json(other({ state: "stopping", at: null })),
    ];
    await tab({}, undefined, id);
    const press = async (name: string) =>
      act(
        async () => void fireEvent.click(screen.getByRole("button", { name })),
      );
    await screen.findByRole("button", { name: "Stop" });
    await press("Stop");
    expect(screen.getByRole("dialog").textContent).toContain(
      "Stop Nova working on this? What it has done so far stays in its files, and Bo Lind can resume it later.",
    );
    await press("Stop now");
    expect(
      await screen.findByText("The work could not be stopped. Try again."),
    ).toBeTruthy();
    await press("Stop");
    server.others = [other({ state: "stopping", at: null, attempt: "first" })];
    await press("Stop now");
    await waitFor(() => expect(box()).toMatch(/^Stopping Nova\./));
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    // The same request, because the first could have arrived.
    expect(server.sent).toHaveLength(2);
    expect(server.sent[0]).toEqual({
      path: `/api/agent-instances/${NOVA}/others-tasks/${id}/stop`,
      body: { operation_id: expect.any(String), attempt: "first" },
    });
    expect(server.sent[1]).toEqual(server.sent[0]);
  });

  test("are stopped in the work that was shown, never in a newer one", async () => {
    const press = async (name: string) =>
      act(
        async () => void fireEvent.click(screen.getByRole("button", { name })),
      );
    server.others = [other({ state: "working", at: since })];
    server.answers = [
      new Error("offline"),
      json({ detail: "x", reason: "newer-work" }, 409),
    ];
    const { client } = await tab({}, undefined, id);
    await screen.findByRole("button", { name: "Stop" });
    await press("Stop");
    // It ends, and is resumed, while the question stands there.
    server.others = [other({ state: "working", at: since, attempt: "second" })];
    await act(async () => void (await client.refetchQueries()));
    await press("Stop now");
    const newer =
      "The work you wanted to stop has already ended. Nova is working on this again.";
    await screen.findByText(newer);
    expect(screen.queryByText(/could not be stopped/)).toBeNull();
    // Asked about the newer one, it is another request.
    await press("Stop");
    server.others = [other({ state: "working", at: since, attempt: "third" })];
    await press("Stop now");
    expect(
      await screen.findByText(
        "The work you wanted to stop has already ended. Nova is working on this again.",
      ),
    ).toBeTruthy();
    expect(server.sent.map(({ body }) => body.attempt)).toEqual([
      "first",
      "second",
    ]);
    expect(server.sent[0]!.body.operation_id).not.toBe(
      server.sent[1]!.body.operation_id,
    );
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  test("offer no Stop while it is not known whether the work still goes on", async () => {
    server.others = [other({ state: "working", at: since, attempt: null })];
    await tab({}, undefined, id);
    await waitFor(() => expect(box()).toMatch(/^Working since/));
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  test("that the giver opened meanwhile show their words instead of a refusal", async () => {
    server.others = [other({ state: "working", at: since })];
    server.answers = [json({ detail: "x", reason: "task-open" }, 409)];
    await tab({}, undefined, id);
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    server.others = [];
    server.works = [
      work({
        id,
        objective: "Read the lease",
        open_to_everyone: true,
        mine: null,
      }),
    ];
    await act(
      async () =>
        void fireEvent.click(screen.getByRole("button", { name: "Stop now" })),
    );
    expect(
      await screen.findByRole("heading", { name: "Read the lease" }),
    ).toBeTruthy();
    await waitFor(() =>
      expect(document.activeElement?.textContent).toBe("Read the lease"),
    );
    expect(document.body.textContent).not.toContain("nothing to stop");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("say that it did not work where the person may not stop anything", async () => {
    server.others = [other({ state: "working", at: since })];
    server.answers = [json({ detail: "x", reason: "stop-not-allowed" }, 403)];
    await tab({}, undefined, id);
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await act(
      async () =>
        void fireEvent.click(screen.getByRole("button", { name: "Stop now" })),
    );
    expect(await screen.findByText(/^That did not work/)).toBeTruthy();
  });

  test.each([
    [404, undefined],
    [409, "already-ended"],
  ])(
    "that ended meanwhile have nothing to stop, and say only who can open them (%s)",
    async (status, reason) => {
      server.others = [other({ state: "working", at: since })];
      server.answers = [json({ detail: "x", reason }, status)];
      await tab({}, undefined, id);
      fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
      server.others = [];
      await act(
        async () =>
          void fireEvent.click(
            screen.getByRole("button", { name: "Stop now" }),
          ),
      );
      await waitFor(() =>
        expect(box()).toBe("Only Bo Lind can open this task."),
      );
      // The button went, and what is said instead has the focus.
      await waitFor(() =>
        expect(document.activeElement).toBe(screen.getByTestId("others-task")),
      );
      expect(
        screen.getByRole("heading", { name: "Bo Lind's task" }),
      ).toBeTruthy();
      expect(
        screen.getByText(
          "There is nothing to stop: Nova has already stopped working on this.",
        ),
      ).toBeTruthy();
    },
  );

  test("whose stop failed while they went from the list have nothing to stop", async () => {
    server.others = [other({ state: "working", at: since })];
    server.answers = [json({ detail: "x" }, 503)];
    await tab({}, undefined, id);
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    server.others = [];
    await act(
      async () =>
        void fireEvent.click(screen.getByRole("button", { name: "Stop now" })),
    );
    await waitFor(() => expect(box()).toBe("Only Bo Lind can open this task."));
    expect(screen.queryByText(/could not be stopped/)).toBeNull();
    expect(screen.getByText(/^There is nothing to stop: Nova/)).toBeTruthy();
  });

  test("keep the focus when the work ends by itself and Stop goes", async () => {
    server.others = [other({ state: "working", at: since })];
    const { client } = await tab({}, undefined, id);
    const stop = await screen.findByRole("button", { name: "Stop" });
    act(() => stop.focus());
    server.others = [other()];
    await act(async () => void (await client.refetchQueries()));
    await waitFor(() => expect(box()).toMatch(/^Waiting for Bo Lind/));
    expect(document.activeElement).toBe(screen.getByTestId("others-task"));
    // Somebody who is elsewhere stays there.
    server.others = [other({ state: "working", at: since })];
    await act(async () => void (await client.refetchQueries()));
    await screen.findByRole("button", { name: "Stop" });
    const row = screen.getByRole("button", { name: /^Bo Lind's task/ });
    act(() => row.focus());
    server.others = [other()];
    await act(async () => void (await client.refetchQueries()));
    await waitFor(() => expect(box()).toMatch(/^Waiting for Bo Lind/));
    expect(document.activeElement).toBe(row);
  });

  test.each([
    ["it ends", () => [other({ state: "did-not-finish", at: since })]],
    ["it waits", () => [other()]],
    ["it is over", () => []],
    [
      "newer work begins",
      () => [other({ state: "working", at: since, attempt: "second" })],
    ],
  ])("say no longer that a stop failed once %s", async (when, later) => {
    const press = async (name: string) =>
      act(
        async () => void fireEvent.click(screen.getByRole("button", { name })),
      );
    const failed = "The work could not be stopped. Try again.";
    server.others = [other({ state: "working", at: since })];
    server.answers = [json({ detail: "x" }, 503)];
    const { client } = await tab({}, undefined, id);
    await screen.findByRole("button", { name: "Stop" });
    await press("Stop");
    await press("Stop now");
    await screen.findByText(failed);
    // Read again, it still works, and it can still be tried.
    await act(async () => void (await client.refetchQueries()));
    expect(screen.getByText(failed)).toBeTruthy();
    server.others = later();
    await act(async () => void (await client.refetchQueries()));
    await waitFor(() => expect(screen.queryByText(failed)).toBeNull());
    // Whoever pressed Stop learns how things are instead.
    expect(
      screen.getByText(
        when === "newer work begins"
          ? /has already ended\. Nova is working/
          : /^There is nothing to stop: Nova/,
      ),
    ).toBeTruthy();
  });

  test("whose stop got stuck can be stopped again, after a failure and after a while", async () => {
    const press = async (name: string) =>
      act(
        async () => void fireEvent.click(screen.getByRole("button", { name })),
      );
    const stuck = other({ state: "stopping", at: null, attempt: "first" });
    server.others = [other({ state: "working", at: since })];
    // The server wrote the stop down and could not pass it on.
    server.answers = [json({ detail: "x" }, 503), json(stuck)];
    await tab({}, undefined, id);
    await screen.findByRole("button", { name: "Stop" });
    await press("Stop");
    server.others = [stuck];
    await press("Stop now");
    await waitFor(() => expect(box()).toMatch(/^Stopping Nova\./));
    expect(
      screen.getByText("The work could not be stopped. Try again."),
    ).toBeTruthy();
    await press("Stop");
    await press("Stop now");
    await waitFor(() => expect(server.sent).toHaveLength(2));
    expect(server.sent[1]).toEqual(server.sent[0]);
    // This time it arrived.
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Stop" })).toBeNull(),
    );
    cleanSynth();

    // Somebody who comes later does not know whether it arrived.
    rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      await tab({}, undefined, id);
      await act(async () => void (await rs.advanceTimersByTimeAsync(1000)));
      expect(box()).toMatch(/^Stopping Nova\./);
      expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
      await act(async () => void (await rs.advanceTimersByTimeAsync(20_000)));
      expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
    } finally {
      rs.useRealTimers();
    }
  });

  const many = (count: number) =>
    Array.from({ length: count }, (_, at) =>
      other({ id: `${at}`.padStart(32, "c"), state: "not-started", at: null }),
    );
  const readOthers = () => asked().filter((url) => url.includes("/others-"));
  const others = () =>
    screen
      .getByRole("heading", { name: /^Other people's tasks/ })
      .closest("div")!;

  test("come a page at a time, and all that is shown is read again", async () => {
    server.othersLimit = 2;
    server.others = many(5);
    const { client } = await tab();
    const older = await screen.findByRole("button", { name: "Show older" });
    expect(groups()).toEqual({
      "Other people's tasks 2+": ["Bo Lind's task", "Bo Lind's task"],
    });
    act(() => older.focus());
    fireEvent.click(older);
    await waitFor(() =>
      expect(within(others()).getAllByRole("listitem")).toHaveLength(4),
    );
    expect(document.activeElement).toBe(older);
    fireEvent.click(older);
    await waitFor(() =>
      expect(within(others()).getAllByRole("listitem")).toHaveLength(5),
    );
    // The button went. The first that it brought has the focus.
    expect(within(others()).queryByRole("button", { name: "Show older" })).toBe(
      null,
    );
    expect(Object.keys(groups())).toEqual(["Other people's tasks 5"]);
    expect(document.activeElement?.getAttribute("data-assignment-row")).toBe(
      server.others[4]!.id,
    );
    // One of an older page is over.
    server.others = server.others.filter((_, at) => at !== 3);
    await act(async () => void (await client.refetchQueries()));
    await waitFor(() =>
      expect(within(others()).getAllByRole("listitem")).toHaveLength(4),
    );
  });

  test("are read by the first page alone until more is asked for", async () => {
    server.othersLimit = 2;
    server.others = many(5);
    const { client } = await tab();
    await screen.findByRole("button", { name: "Show older" });
    await act(async () => void (await client.refetchQueries()));
    expect(readOthers().length).toBeGreaterThan(1);
    expect(readOthers().filter((url) => url.includes("cursor="))).toEqual([]);
  });

  test("are found although a page has none that go on", async () => {
    server.othersLimit = 2;
    server.others = [
      ...[1, 2, 3, 4].map(() => other({ id: "stopped" })),
      other(),
    ];
    await tab();
    expect(await screen.findByText("Bo Lind's task")).toBeTruthy();
    expect(Object.keys(groups())).toEqual(["Other people's tasks 1"]);
  });

  test("are found by their address on a later page", async () => {
    server.othersLimit = 2;
    server.others = [...many(4), other()];
    await tab({}, undefined, id);
    await waitFor(() => expect(box()).toMatch(/^Waiting for Bo Lind/));
    expect(readOthers().length).toBeLessThan(9);
  });

  test("load no more pages than the one that has the task of the address", async () => {
    server.othersLimit = 2;
    server.others = [...many(2), other(), ...many(9).slice(3)];
    await tab({}, undefined, id);
    await waitFor(() => expect(box()).toMatch(/^Waiting for Bo Lind/));
    expect(readOthers().some((url) => url.includes("cursor=4"))).toBe(false);
  });

  test("are looked through once for one that is over, and then read as before", async () => {
    server.othersLimit = 2;
    server.others = many(7);
    const { client } = await tab({}, undefined, id);
    await screen.findByText("This assignment is not available to you.");
    expect(readOthers().filter((url) => url.includes("cursor=6"))).toHaveLength(
      1,
    );
    const before = readOthers().length;
    await act(
      async () =>
        void (await client.refetchQueries({
          predicate: ({ queryKey }) => queryKey[0] !== "others-page",
        })),
    );
    expect(
      readOthers()
        .slice(before)
        .filter((url) => url.includes("cursor=")),
    ).toEqual([]);
    expect(Object.keys(groups())).toEqual(["Other people's tasks 2+"]);
  });

  test("offer another try when an older page does not come", async () => {
    server.othersLimit = 2;
    server.others = many(3);
    await tab();
    const older = await screen.findByRole("button", { name: "Show older" });
    const answer = nav.fetch.getMockImplementation()!;
    nav.fetch.mockImplementation(async (url: string, init?: RequestInit) =>
      url.includes("cursor=")
        ? json({ detail: "x" }, 422)
        : ((await answer(url, init)) as Response),
    );
    fireEvent.click(older);
    await waitFor(() => expect(older.textContent).toBe("Try again"));
    expect(within(others()).getAllByRole("listitem")).toHaveLength(2);
    nav.fetch.mockImplementation(answer);
    fireEvent.click(older);
    await waitFor(() =>
      expect(within(others()).getAllByRole("listitem")).toHaveLength(3),
    );
  });

  test("of somebody unknown still make a sentence", async () => {
    server.others = [other({ giver_id: null })];
    await tab({}, undefined, id);
    expect(
      await screen.findByRole("heading", { name: "A colleague's task" }),
    ).toBeTruthy();
    expect(box()).toMatch(
      /^Waiting for a colleague since yesterday\.Only a colleague can/,
    );
  });
});
