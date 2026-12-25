import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useLayoutEffect, useState } from "react";

const address = rs.hoisted(() => ({ search: "" }));
rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(address.search),
  usePathname: () => "/workspace/attention",
  useRouter: () => ({ replace: rs.fn() }),
}));
rs.mock("@/components/ui/sidebar", () => ({
  SidebarTrigger: () => null,
  SidebarMenuButton: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuItem: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "toni",
      permissions: ["agents:read", "agents:write", "runs:create"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Bo",
  usePersonNames: (ids: string[]) => new Map(ids.map((id) => [id, "Bo"])),
}));
rs.mock("@/components/workspace/instances/area-files", () => ({
  AreaFiles: () => null,
}));

import AttentionPage from "@/app/workspace/attention/page";
import { AttentionNav } from "@/components/workspace/attention/nav";
import { WorkPanel } from "@/components/workspace/instances/work-panel";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { AttentionEntry, TaskEntry } from "@/core/attention/entries";
import { useAgentInstances } from "@/core/features";
import type { SynthTask, TaskTime } from "@/core/synth-tasks/api";

import { workInstance, workRecord } from "../../../fixtures/agent-work";
import {
  newestFirst,
  questionEntry,
  SYNTH,
  synthTask,
  taskEntry,
  taskTime,
} from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const DAY = 86_400_000;
const ago = (days: number) => new Date(Date.now() - days * DAY).toISOString();
const RESULT = "e".repeat(32);
const PIECE = "c".repeat(32);

function reported(overrides: Partial<WorkRecord> = {}): WorkRecord {
  return {
    ...workRecord(),
    creator_id: "toni",
    objective: "Count the shelves",
    review_required: false,
    status: "completed",
    review_state: "reported",
    outcome: {
      id: RESULT,
      statement: "All 40 shelves are counted.",
      evidence_revision: 1,
      sources: [],
    },
    attempt: { ...workRecord().attempt!, status: "succeeded" },
    ...overrides,
  };
}

/** A Gateway in memory, so that the reads, the gate and the report are the real ones. */
const server = {
  open: true,
  owner: "toni",
  entries: [] as AttentionEntry[],
  tasks: [] as SynthTask[],
  works: {} as Record<string, WorkRecord>,
  earlier: [] as TaskTime[],
  opened: [] as string[],
  /** Where the web reported it. */
  reported: [] as string[],
  commands: [] as Record<string, unknown>[],
  asked: [] as string[],
  settledAt: "",
  refuse: "",
  because: "",
  failOpened: 0,
  hold: undefined as Promise<void> | undefined,
  holdTasks: undefined as Promise<void> | undefined,
  holdLists: undefined as Promise<void> | undefined,
};
function gate() {
  let open = () => undefined as void;
  const closed = new Promise<void>((done) => (open = done));
  return [closed, () => act(async () => open())] as const;
}
const waits = (entry: AttentionEntry) =>
  entry.kind === "request"
    ? entry.request.state === "pending" || !!entry.to_resume
    : entry.waits;

async function gateway(input: RequestInfo | URL, init?: RequestInit) {
  const url = new URL(
    input instanceof Request ? input.url : String(input),
    "http://localhost",
  );
  const path = url.pathname;
  const answer = (json: unknown, status = 200) =>
    Response.json(json, { status });
  server.asked.push(path + url.search);
  if (path.endsWith("/api/features"))
    return answer({
      agents_api: { enabled: true },
      agent_instances: {
        enabled: true,
        execution: "ready",
        reason: null,
        synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
      },
      ...(server.open ? { synth_tasks: true } : {}),
    });
  if (path.endsWith("/api/attention")) {
    const view = url.searchParams.get("view");
    const start = Number(url.searchParams.get("cursor") ?? 0);
    const all = newestFirst(server.entries);
    const shown =
      view === "all" ? all : view === "pending" ? all.filter(waits) : [];
    const page = answer({
      entries: shown.slice(start, start + 50),
      counts: { pending: all.filter(waits).length, answered: 0 },
      next_cursor: shown.length > start + 50 ? String(start + 50) : null,
    });
    await server.holdLists;
    return page;
  }
  if (path.endsWith("/opened")) {
    server.reported.push(path);
    const { key } = JSON.parse(init?.body as string) as { key: string };
    if (server.failOpened-- > 0) throw new TypeError("offline");
    server.opened.push(key);
    await server.hold;
    server.entries = server.entries.map((entry) =>
      entry.key === key
        ? ({ ...entry, waits: false } as AttentionEntry)
        : entry,
    );
    for (const work of Object.values(server.works))
      if (work.news_key === key) work.news_key = null;
    return answer({ id: "count", waits: false });
  }
  if (path.endsWith("/earlier")) {
    const time = url.searchParams.get("time");
    return answer({
      times: server.earlier
        .filter(({ id }) => !time || id === time)
        .slice(0, Number(url.searchParams.get("limit") ?? 20)),
      next_cursor: null,
    });
  }
  if (path.includes("/api/synth-tasks/")) return answer(server.tasks[0]);
  if (path.endsWith("/tasks")) {
    await server.holdTasks;
    return answer({ tasks: server.tasks });
  }
  if (path.endsWith("/commands")) {
    server.commands.push(JSON.parse(init?.body as string));
    if (server.refuse)
      return answer(
        { detail: "", reason: server.refuse, because: server.because },
        409,
      );
    const next = reported({
      status: "open",
      review_state: "none",
      revision: 6,
    });
    server.works[PIECE] = next;
    return answer(next);
  }
  if (path.endsWith("/history"))
    return answer({
      events: [
        {
          id: "1",
          revision: 5,
          action: "attempt_settled",
          actor_id: "toni",
          created_at: server.settledAt,
          record: { ...reported() },
          report: { attempt_id: "d".repeat(32) },
        },
      ],
      has_more: false,
    });
  if (path.endsWith("/lifecycle")) return answer({ operations: [] });
  if (path.endsWith("/definition")) return answer({ settings: {} });
  if (path.endsWith("/work"))
    return answer({ work: [], total: 0, next_cursor: null });
  const work = Object.values(server.works).find((w) => path.endsWith(w.id));
  if (work) return answer(work);
  if (path.endsWith(`/agent-instances/${SYNTH}`)) return answer(synth());
  if (path.endsWith("/api/human-input"))
    return answer({
      requests: [],
      counts: { pending: 0, answered: 0 },
      has_more: false,
    });
  return answer({}, 404);
}
const synth = () =>
  workInstance({
    name: "Stock keeper",
    owner_id: server.owner,
    access: server.owner === "toni" ? "owner" : "shared",
  });

/** The page beside the menu; an address written to the history is shown, as Next does it. */
function Screen({ children }: { children?: React.ReactNode }) {
  const [, again] = useState(0);
  // The menu asks nothing before it knows what the deployment offers.
  const available = useAgentInstances().enabled;
  useLayoutEffect(() => {
    const pushState = window.history.pushState.bind(window.history);
    const replaceState = window.history.replaceState.bind(window.history);
    const follow =
      (write: History["pushState"]): History["pushState"] =>
      (data, title, url) => {
        write(data, title, url);
        address.search = location.search;
        again((n) => n + 1);
      };
    window.history.pushState = follow(pushState);
    window.history.replaceState = follow(replaceState);
    return () => {
      window.history.pushState = pushState;
      window.history.replaceState = replaceState;
    };
  }, []);
  return (
    <>
      <AttentionNav enabled={available} />
      {children ?? <AttentionPage />}
    </>
  );
}
function start(search = "", locale?: "en-US" | "zh-CN") {
  address.search = search;
  return renderSynth(<Screen />, locale);
}
const rows = () =>
  [...document.querySelectorAll<HTMLElement>("[data-input-row]")].map(
    (row) => row.dataset.inputRow,
  );
const row = (name: RegExp) => screen.findByRole("button", { name });

beforeEach(() => {
  rs.stubGlobal("fetch", rs.fn(gateway));
  window.history.replaceState(null, "", "/workspace/attention");
  Object.assign(server, {
    open: true,
    owner: "toni",
    entries: [
      questionEntry({ id: "a1", question: "Which aisle?", updated_at: ago(2) }),
      taskEntry({ at: ago(1) }),
      questionEntry({ id: "b1", question: "Which list?", updated_at: ago(0) }),
    ],
    tasks: [synthTask()],
    works: { [PIECE]: reported() },
    earlier: [],
    opened: [],
    reported: [],
    commands: [],
    asked: [],
    settledAt: ago(1),
    refuse: "",
    because: "",
    failOpened: 0,
    hold: undefined,
    holdTasks: undefined,
    holdLists: undefined,
  });
});
afterEach(() => {
  cleanSynth();
  rs.unstubAllGlobals();
});

it("lists questions, results and failed times in one order, each by its kind, title, synth and day", async () => {
  server.entries.push(
    taskEntry({
      kind: "unfinished",
      key: "f1",
      state: "error",
      at: "2026-01-05T12:00:00Z",
      task: { id: "wash", name: "Wash the van" },
      work_id: "9".repeat(32),
    }),
  );
  start();
  await screen.findByRole("tab", { name: "Waiting for you 4" });
  expect(rows()).toEqual(["b1", RESULT, "a1", "f1"]);
  await row(/^Question Which list\? Stock keeper · today$/);
  await row(/^New result Count the shelves Stock keeper · yesterday$/);
  await row(
    /^Did not finish Wash the van Stock keeper stopped because of an error · Jan 5/,
  );
  expect(screen.getByLabelText("4 waiting for you").textContent).toBe("4");
  expect(server.asked.some((path) => path.includes("/human-input"))).toBe(
    false,
  );
});

it("does not say of a question that it waits once nobody can use an answer", async () => {
  server.entries = [
    questionEntry({ id: "a1", question: "Which aisle?" }),
    questionEntry({ id: "b1", question: "Which list?", can_answer: false }),
  ];
  start();
  fireEvent.click(await screen.findByRole("tab", { name: "All" }));
  await row(/^Question Which aisle\? Waiting for you · Stock keeper/);
  await row(/^Question Which list\? Stock keeper/);
});

it("counts an opened result no more at onceand keeps it where it stands until the page is left", async () => {
  const [hold, answer] = gate();
  server.hold = hold;
  const { client, unmount } = start();
  const entry = await row(/New result/);
  entry.focus();
  fireEvent.click(entry);
  // The server has not answered yet.
  await screen.findByRole("tab", { name: "Waiting for you 2" });
  expect(screen.getByLabelText("2 waiting for you")).toBeTruthy();
  expect(rows()).toEqual(["b1", RESULT, "a1"]);
  // The rows and the number agree.
  await row(/^New result · opened Count the shelves/);
  expect(screen.getAllByText(/· opened/)).toHaveLength(1);
  await answer();
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  expect(server.opened).toEqual([RESULT]);
  expect(rows()).toEqual(["b1", RESULT, "a1"]);
  // Another one is read, and the list is left and seen again.
  fireEvent.click(await row(/Which list/));
  fireEvent.click(screen.getByRole("tab", { name: "All" }));
  await row(/^Result Count the shelves/);
  fireEvent.click(screen.getByRole("tab", { name: "Waiting for you 2" }));
  await row(/New result/);
  expect(rows()).toEqual(["b1", RESULT, "a1"]);
  unmount();
  start();
  await screen.findByRole("tab", { name: "Waiting for you 2" });
  expect(rows()).toEqual(["b1", "a1"]);
});

it("puts a newer result in the place of the one that was opened", async () => {
  const { client } = start();
  fireEvent.click(await row(/New result/));
  await waitFor(() => expect(server.opened).toEqual([RESULT]));
  server.entries.push(
    taskEntry({ key: "n2", at: ago(0), work_id: "7".repeat(32) }),
  );
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(rows()).toEqual(["n2", "b1", "a1"]));
  expect(screen.getByRole("tab", { name: "Waiting for you 3" })).toBeTruthy();
});

it("puts the question of a newer piece in the place of the result that was opened", async () => {
  const { client } = start();
  fireEvent.click(await row(/New result/));
  await waitFor(() => expect(server.opened).toEqual([RESULT]));
  // The server names one entry for each task, and now that is the question.
  server.entries = [
    ...server.entries.filter(({ key }) => key !== RESULT),
    questionEntry(
      {
        id: "q9",
        question: "Which shelf?",
        updated_at: ago(0),
        work_id: "7".repeat(32),
      },
      "count",
    ),
  ];
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(rows()).toContain("q9"));
  expect(rows()).not.toContain(RESULT);
});

it("is not counted again by a read that was already under way", async () => {
  const { client } = start();
  const entry = await row(/New result/);
  const [holdLists, late] = gate();
  const [hold, confirm] = gate();
  Object.assign(server, { holdLists, hold });
  const before = server.asked.length;
  act(() => void client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(server.asked.length).toBeGreaterThan(before));
  fireEvent.click(entry);
  await screen.findByRole("tab", { name: "Waiting for you 2" });
  await late();
  await act(() => new Promise<void>((done) => setTimeout(done, 20)));
  expect(screen.getByRole("tab", { name: "Waiting for you 2" })).toBeTruthy();
  expect(screen.getByLabelText("2 waiting for you")).toBeTruthy();
  await confirm();
});

it("keeps the entry of a page that was opened by its address", async () => {
  const [hold, answer] = gate();
  server.holdTasks = hold;
  start(`?synth=${SYNTH}&work=${PIECE}`);
  await screen.findByRole("tab", { name: "Waiting for you 3" });
  await answer();
  await screen.findByRole("tab", { name: "Waiting for you 2" });
  expect(server.opened).toEqual([RESULT]);
  expect(rows()).toEqual(["b1", RESULT, "a1"]);
  expect((await row(/New result/)).getAttribute("aria-current")).toBe("true");
});

it("reports a result opened on the page of its synth", async () => {
  const [hold, answer] = gate();
  server.holdTasks = hold;
  renderSynth(
    <Screen>
      <WorkPanel
        instance={synth()}
        canRead
        canWrite
        lifecyclePending={false}
        initialWork={PIECE}
      />
    </Screen>,
  );
  await screen.findByLabelText("3 waiting for you");
  await answer();
  await waitFor(() => expect(server.opened).toEqual([RESULT]));
  await screen.findByLabelText("2 waiting for you");
});

it.each(["a colleague", "an earlier result", "a hidden window"])(
  "does not report %s",
  async (who) => {
    if (who === "a colleague") server.owner = "bo";
    if (who === "an earlier result")
      server.tasks = [synthTask({ key: "n2", work_id: "7".repeat(32) })];
    const hidden = rs
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue(who === "a hidden window" ? "hidden" : "visible");
    start(`?synth=${SYNTH}&work=${PIECE}`);
    await screen.findByText("All 40 shelves are counted.");
    await act(async () => undefined);
    if (who !== "a colleague")
      await waitFor(() =>
        expect(server.asked.some((path) => /\/tasks\b/.test(path))).toBe(true),
      );
    expect(server.opened).toEqual([]);
    hidden.mockReturnValue("visible");
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    if (who === "a hidden window")
      await waitFor(() => expect(server.opened).toEqual([RESULT]));
    hidden.mockRestore();
  },
);

it("counts it again when the report did not arrive, and sends it when the window is seen again", async () => {
  server.failOpened = 1;
  start();
  fireEvent.click(await row(/New result/));
  await waitFor(() => expect(server.failOpened).toBe(0));
  await screen.findByRole("tab", { name: "Waiting for you 3" });
  expect(screen.queryByText(/· opened/)).toBeNull();
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
  await waitFor(() => expect(server.opened).toEqual([RESULT]));
  await screen.findByRole("tab", { name: "Waiting for you 2" });
});

it.each([
  [
    "synth_paused",
    "It did not run yesterday, because Stock keeper was paused.",
  ],
  ["could_not_start", "It did not start yesterday."],
])(
  "shows a time that made nothing (%s) and reports it",
  async (state, told) => {
    server.entries = [
      taskEntry({
        kind: "unfinished",
        key: "time-1",
        state,
        at: ago(1),
        work_id: null,
        result: null,
      }),
    ];
    // More came after it than one page holds.
    server.earlier = Array.from({ length: 101 }, (_, i) =>
      taskTime({
        id: `time-${101 - i}`,
        key: `time-${101 - i}`,
        at: ago(i === 100 ? 1 : 0),
        state,
      }),
    );
    start();
    fireEvent.click(await row(/Did not finish/));
    const heading = await screen.findByRole("heading", {
      name: "Count the shelves",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(screen.getByText(told)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Stock keeper" }).getAttribute("href"),
    ).toContain(SYNTH);
    await waitFor(() => expect(server.opened).toEqual(["time-1"]));
    await screen.findByRole("tab", { name: "Waiting for you" });
    expect(rows()).toEqual(["time-1"]);
  },
);

it("goes through the views with the arrow keys and says what appears here when nothing waits", async () => {
  server.entries = [];
  start();
  await screen.findByText("Questions and results of your synths appear here.");
  const tab = (name: string) =>
    within(screen.getByRole("tablist", { name: "Attention" })).getByRole(
      "tab",
      {
        name,
      },
    );
  fireEvent.keyDown(tab("Waiting for you"), { key: "ArrowLeft" });
  await waitFor(() => expect(document.activeElement).toBe(tab("All")));
  expect(tab("All").tabIndex).toBe(0);
  expect(tab("Answered").tabIndex).toBe(-1);
});

it("loads all that waits, and older ones of everything when asked", async () => {
  server.entries = Array.from({ length: 120 }, (_, i) =>
    questionEntry({ id: `q${i}`, question: `Shelf ${i}?`, updated_at: ago(i) }),
  );
  start();
  await waitFor(() => expect(rows()).toHaveLength(120));
  fireEvent.click(screen.getByRole("tab", { name: "All" }));
  await waitFor(() => expect(rows()).toHaveLength(50));
  fireEvent.click(screen.getByRole("button", { name: "Show older" }));
  await waitFor(() => expect(rows()).toHaveLength(100));
  expect((document.activeElement as HTMLElement).dataset.inputRow).toBe("q50");
  fireEvent.click(screen.getByRole("button", { name: "Show older" }));
  await waitFor(() => expect(rows()).toHaveLength(120));
  expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
});

/** Work without a set time. */
const given = (overrides: Partial<TaskEntry> = {}) =>
  taskEntry({
    task: { id: null, name: "Compare the two lists\nand say which counts" },
    time_id: null,
    ...overrides,
  });

it.each(["toni", "bo"])(
  "reports work without a set time where it was done, also on the synth of %s",
  async (owner) => {
    server.owner = owner;
    server.entries = [given({ at: ago(1), key: "n1" })];
    server.tasks = [];
    server.works = {
      [PIECE]: reported({
        objective: "Compare",
        mine: "giver",
        news_key: "n1",
      }),
    };
    start();
    fireEvent.click(
      await row(/^New result Compare the two lists Stock keeper · yesterday$/),
    );
    await screen.findByText("All 40 shelves are counted.");
    await waitFor(() => expect(server.opened).toEqual(["n1"]));
    expect(server.reported[0]).toMatch(
      new RegExp(`/api/agent-instances/${SYNTH}/work/${PIECE}/opened$`),
    );
    await screen.findByRole("tab", { name: "Waiting for you" });
    await row(/^New result · opened Compare/);
  },
);

it("reports nothing of work that asks something, or that is news to nobody", async () => {
  server.tasks = [];
  server.works = {
    [PIECE]: reported({ mine: "giver", news_key: null }),
  };
  start(`?synth=${SYNTH}&work=${PIECE}`);
  await screen.findByText("All 40 shelves are counted.");
  await act(async () => new Promise((done) => setTimeout(done, 30)));
  expect(server.opened).toEqual([]);
});

it("keeps two of them apart that were opened", async () => {
  server.tasks = [];
  const second = "7".repeat(32);
  server.entries = [
    given({ at: ago(1), key: "n1" }),
    given({
      at: ago(2),
      key: "n2",
      work_id: second,
      task: { id: null, name: "Read the lease" },
    }),
  ];
  server.works = {
    [PIECE]: reported({ mine: "giver", news_key: "n1" }),
    [second]: reported({ id: second, mine: "giver", news_key: "n2" }),
  };
  const { client } = start();
  fireEvent.click(await row(/Compare/));
  await waitFor(() => expect(server.opened).toEqual(["n1"]));
  fireEvent.click(await row(/Read the lease/));
  await waitFor(() => expect(server.opened).toEqual(["n1", "n2"]));
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  expect(rows()).toEqual(["n1", "n2"]);
  // Now the first asks something, and that stands in its place.
  server.entries.push(
    questionEntry({ id: "q9", updated_at: ago(0), work_id: PIECE }),
  );
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(rows()).toEqual(["q9", "n2"]));
});

it("moves the focus on when the row that had it leaves", async () => {
  server.tasks = [];
  server.entries = ["n1", "n2", "n3"].map((key, at) =>
    given({
      key,
      at: ago(at + 1),
      work_id: key[1]!.repeat(32),
      task: { id: null, name: `Compare ${key}` },
    }),
  );
  const { client } = start();
  const focus = async (name: RegExp) => {
    const one = await row(name);
    act(() => one.focus());
  };
  const without = async (key: string) => {
    server.entries = server.entries.filter((entry) => entry.key !== key);
    await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
    await waitFor(() => expect(rows()).not.toContain(key));
  };
  await focus(/Compare n2/);
  await without("n2");
  expect(document.activeElement).toBe(await row(/Compare n3/));
  // There is none after the last one.
  await without("n3");
  expect(document.activeElement).toBe(await row(/Compare n1/));
  await without("n1");
  expect(document.activeElement?.textContent).toBe("Nothing needs your input.");
});

it("leaves the focus alone where it is elsewhere", async () => {
  server.tasks = [];
  server.entries = [given({ at: ago(1), key: "n1" })];
  const { client } = start();
  const one = await row(/Compare the two lists/);
  act(() => one.focus());
  act(() => one.blur());
  server.entries = [];
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(rows()).toEqual([]));
  expect(document.activeElement).toBe(document.body);
});

it("takes an opened one away once the reader may not open it any more", async () => {
  server.tasks = [];
  server.entries = [given({ at: ago(1), key: "n1" })];
  server.works = {
    [PIECE]: reported({ mine: "giver", news_key: "n1" }),
  };
  const { client } = start();
  fireEvent.click(await row(/Compare the two lists/));
  await waitFor(() => expect(server.opened).toEqual(["n1"]));
  await row(/^New result · opened Compare/);
  server.works = {};
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(rows()).toEqual([]));
  expect(
    screen.queryByRole("button", { name: /Compare the two lists/ }),
  ).toBeNull();
});

it.each([
  ["en-US", "bo", /^Stopped Read the lease By Bo · yesterday$/],
  ["en-US", null, /^Stopped Read the lease Stock keeper · yesterday$/],
  ["zh-CN", "bo", /^已停止 Read the lease 由 Bo 停止 · 昨天$/],
] as const)("says who stopped the work (%s, %s)", async (locale, by, told) => {
  server.entries = [
    given({
      kind: "stopped",
      key: "s1",
      at: ago(1),
      by,
      task: { id: null, name: "Read the lease" },
    }),
  ];
  await act(async () => void start("", locale));
  await row(told);
});

it("says for whom the synth asks, and only to somebody else", async () => {
  server.entries = [
    questionEntry({
      id: "a1",
      question: "Which aisle?",
      updated_at: ago(1),
      giver_id: "bo",
      mine: null,
    }),
    questionEntry({
      id: "b1",
      question: "Which list?",
      updated_at: ago(2),
      giver_id: "bo",
      mine: "account-off",
    }),
  ];
  const view = start();
  await row(
    /^Question Which aisle\? Stock keeper, working for Bo · yesterday$/,
  );
  await row(/^Question Which list\? Stock keeper · /);
  view.unmount();
  await act(async () => void start("", "zh-CN"));
  await row(/Stock keeper，正在为 Bo 工作 · 昨天$/);
});

it("leads whoever has a task in hand to the work that nobody resumed", async () => {
  server.tasks = [];
  server.entries = [
    {
      ...questionEntry({
        id: "a1",
        question: "Which aisle?",
        state: "closed",
        closed_reason: "decided",
        updated_at: ago(0),
        work_id: PIECE,
        giver_id: "toni",
        mine: "giver",
      }),
      to_resume: true,
    },
  ];
  server.works = {
    [PIECE]: reported({
      status: "open",
      review_state: "none",
      outcome: null,
      mine: "giver",
      last_action: "decide",
    }),
  };
  start();
  fireEvent.click(
    await row(/^Answered · not resumed Which aisle\? Stock keeper · today$/),
  );
  await screen.findByRole("button", { name: "Resume" });
  expect(new URLSearchParams(location.search).get("work")).toBe(PIECE);
  const [entry] = screen.getAllByRole("button", { name: /Which aisle/ });
  expect(entry!.getAttribute("aria-current")).toBe("true");
  // It waits until the work goes on, not until it was seen.
  expect(rows()).toEqual(["a1"]);
  expect(server.opened).toEqual([]);
});

it("speaks Chinese", async () => {
  server.entries = [
    taskEntry({ at: ago(1) }),
    taskEntry({
      kind: "unfinished",
      key: "f1",
      at: ago(0),
      state: "error",
      task: { id: "wash", name: "Wash the van" },
    }),
  ];
  await act(async () => void start("", "zh-CN"));
  await row(/^新结果 Count the shelves Stock keeper · 昨天$/);
  await row(/^未完成 Wash the van Stock keeper 因出错而停止 · 今天$/);
});

const askForChanges = async () => {
  fireEvent.click(
    await screen.findByRole("button", { name: "Request changes" }),
  );
  return screen.findByRole("dialog", { name: "Request changes" });
};

it.each([
  [
    1,
    "en-US",
    "This changes the result of yesterday only. To change what it does every time, edit the task.",
  ],
  [1, "zh-CN", "这只会修改昨天的结果。要更改每次执行的内容，请编辑任务。"],
] as const)(
  "says that changes concern one result of a repeating task (%s day, %s)",
  async (days, locale, told) => {
    server.settledAt = ago(days);
    await act(async () => void start(`?synth=${SYNTH}&work=${PIECE}`, locale));
    const name = locale === "en-US" ? "Request changes" : "要求修改";
    fireEvent.click(await screen.findByRole("button", { name }));
    const dialog = await screen.findByRole("dialog", { name });
    const line = within(dialog).getByText(told);
    const field = within(dialog).getByRole("textbox");
    expect(field.getAttribute("aria-describedby")!.split(" ")).toContain(
      line.id,
    );
    expect(document.activeElement).toBe(field);
  },
);

it("names an older day in full and sends the request", async () => {
  server.settledAt = "2026-01-05T12:00:00Z";
  start(`?synth=${SYNTH}&work=${PIECE}`);
  const dialog = await askForChanges();
  expect(within(dialog).getByText(/result of Monday, Jan 5/)).toBeTruthy();
  fireEvent.change(within(dialog).getByRole("textbox"), {
    target: { value: "Count aisle 3 again." },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Send only" }));
  await waitFor(() =>
    expect(server.commands).toMatchObject([
      { action: "changes_requested", note: "Count aisle 3 again." },
    ]),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it.each([
  [
    "newer-piece",
    "result",
    "A newer result has come since. Ask for changes to that one.",
  ],
  [
    "newer-piece",
    "question",
    "The task has run again since and asks a question. Answer that one first.",
  ],
  [
    "piece-working",
    "",
    "The task is about to run again. Wait for the new result.",
  ],
])(
  "keeps what was typed and says why it is refused: %s %s",
  async (reason, because, told) => {
    const { client } = start(`?synth=${SYNTH}&work=${PIECE}`);
    const dialog = await askForChanges();
    const field = within(dialog).getByRole<HTMLTextAreaElement>("textbox");
    fireEvent.change(field, { target: { value: "Count aisle 3 again." } });
    server.tasks = [synthTask({ key: "n2", work_id: "7".repeat(32) })];
    Object.assign(server, { refuse: reason, because });
    await act(() => client.invalidateQueries());
    expect(field.value).toBe("Count aisle 3 again.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Send only" }));
    await within(dialog).findByText(told);
    expect(field.value).toBe("Count aisle 3 again.");
  },
);

it.each([
  ["a task for one time", { schedule_type: "once" as const }],
  ["an earlier result", { work_id: "7".repeat(32) }],
  ["a withdrawn task", { withdrawn: { by: "toni", at: null } }],
])("offers no changes for %s", async (_what, difference) => {
  server.tasks = [synthTask(difference)];
  start(`?synth=${SYNTH}&work=${PIECE}`);
  await screen.findByText("All 40 shelves are counted.");
  await waitFor(() =>
    expect(server.asked.some((path) => /\/tasks\b/.test(path))).toBe(true),
  );
  await act(async () => undefined);
  expect(screen.queryByRole("button", { name: "Request changes" })).toBeNull();
});

it("stays as released while tasks of synths are closed", async () => {
  server.open = false;
  start(`?synth=${SYNTH}&task=count&time=time-1`);
  await screen.findByText(
    "When a synth needs a file, a fact or a decision from you, the question appears here.",
  );
  expect(
    server.asked.filter((path) => /\/api\/attention|tasks/.test(path)),
  ).toEqual([]);
  expect(screen.getByText("Choose one to read it.")).toBeTruthy();
});
