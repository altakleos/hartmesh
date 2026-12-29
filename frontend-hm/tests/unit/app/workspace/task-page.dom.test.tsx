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
    ["bo", "Bo Lind"],
    ["toni", "you"],
  ]);
  return {
    usePersonName: (id: string, position?: boolean | "sentence") =>
      id === "toni" && position !== true ? "You" : (people.get(id) ?? null),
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
import type { SynthTaskDetail, TaskTime } from "@/core/synth-tasks/api";
import { takeRow } from "@/core/tasks/way-back";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { synthTaskDetail, taskTime } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { json, NOVA, serve, server } from "../../helpers/task-server";

const PIECE = "c".repeat(32);
const LATER = "9".repeat(32);
const AT = "2026-12-14T08:20:00Z";
const zone = { timezone: "UTC", next_run_at: "2035-01-01T15:00:00Z" };

function reported(overrides: Partial<WorkRecord> = {}): WorkRecord {
  return {
    ...workRecord(),
    id: PIECE,
    instance_id: NOVA,
    creator_id: "toni",
    objective: "Count the shelves",
    review_required: false,
    status: "completed",
    review_state: "reported",
    outcome: {
      id: "e".repeat(32),
      statement: "All 40 shelves are counted.",
      evidence_revision: 1,
      sources: [],
    },
    attempt: {
      ...workRecord().attempt!,
      status: "succeeded",
      started_at: AT,
    },
    ...overrides,
  };
}
const unfinished = (attempt: Partial<NonNullable<WorkRecord["attempt"]>>) =>
  reported({
    status: "open",
    review_state: "none",
    outcome: null,
    attempt: { ...reported().attempt!, status: "failed", ...attempt },
  });

/** It waits for a person, and no time was skipped for it yet. */
const waiting = (state: "question" | "answered" | "changes") => ({
  state,
  next_blocked: state,
  last: taskTime({ at: AT, state }),
});
const refusedStart = {
  state: "could_not_start",
  next_blocked: "ceiling",
  last: taskTime({
    at: AT,
    state: "could_not_start",
    detail: { code: "ceiling" },
  }),
} as const;

/** The synth and its task on the server; `owner` is null while nobody has it. */
function given(
  overrides: Partial<SynthTaskDetail> = {},
  {
    owner = "toni",
    synth = {},
    piece = reported(),
  }: {
    owner?: string | null;
    synth?: Partial<SynthDetail>;
    piece?: WorkRecord | null;
  } = {},
) {
  const nova = synthDetail({
    id: NOVA,
    name: "Nova",
    owner_id: owner,
    access: owner === "toni" ? "owner" : "shared",
    ...synth,
  });
  server.synths = [nova];
  server.work = piece;
  server.timed = synthTaskDetail({
    name: "Shelves",
    synth: { id: NOVA, name: "Nova", status: nova.status, owner_id: owner },
    shared: true,
    ...zone,
    state: "result",
    last: taskTime({ at: AT }),
    work_id: piece?.id ?? null,
    piece,
    acts: owner === "toni" ? ["change", "withdraw", "pause", "run"] : [],
    ...overrides,
  });
}

/** An address written to the history is shown, as Next does it. */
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
async function start(query = "?task=count", locale?: "zh-CN") {
  window.history.replaceState(null, "", `/workspace/scheduled-tasks${query}`);
  await act(
    async () =>
      void renderSynth(<Follow>{() => <ScheduledTasksPage />}</Follow>, locale),
  );
}
const open = async (query?: string, locale?: "zh-CN") => {
  await start(query, locale);
  return screen.findByRole("heading", { name: "Shelves" });
};
const box = () =>
  document.querySelector<HTMLElement>("[data-task-box]")?.textContent;
const news = () =>
  act(async () => void window.dispatchEvent(new Event("visibilitychange")));
const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const acted = () => server.sent.filter(({ path }) => !path.endsWith("/opened"));

beforeEach(() => {
  serve(nav.fetch);
  nav.push.mockReset();
  nav.replace.mockReset();
  takeRow();
});
afterEach(cleanSynth);

describe("the page of a synth's task", () => {
  test("says when it runs, what came of it last and what it is, in this order", async () => {
    given({ success_criteria: "All of them", responsibility: "Stock" });
    const heading = await open();
    await waitFor(() => expect(document.activeElement).toBe(heading));
    const result = await screen.findByText("All 40 shelves are counted.");
    const task = screen.getByRole("heading", { name: "The task" });
    const first = document.querySelector("[data-task-box]")!;
    const follows = (one: Element, other: Element) =>
      one.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING;
    expect(follows(heading, first)).toBeTruthy();
    expect(follows(first, result)).toBeTruthy();
    expect(follows(result, task)).toBeTruthy();
    // The files and the history of that work wait below, so the earlier times follow its result.
    for (const besides of [
      await screen.findByRole("heading", { level: 3, name: "Files" }),
      screen.getByRole("button", { name: "History" }),
    ])
      expect(follows(task, besides)).toBeTruthy();
    expect(heading.parentElement!.textContent).toContain(
      "Nova · Given by you, Dec 1",
    );
    expect(box()).toMatch(/Runs next .+Last time: .+, done\./);
    for (const said of ["Count the shelves", "All of them", "Stock"])
      expect(screen.getByText(said)).toBeTruthy();
    // It says neither twice, nor what holds for a single time only.
    expect(screen.queryByText("Brief")).toBeNull();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Request changes" }),
    ).toBeTruthy();
    // Having seen it ends the waiting.
    expect(server.sent.map(({ path }) => path)).toEqual([
      "/api/synth-tasks/count/opened",
    ]);
  });

  test.each<[string, Partial<SynthTaskDetail>, string, boolean]>([
    ["closed", { open_to_everyone: false, mine: "giver" }, "Only you · ", true],
    [
      "open",
      { open_to_everyone: true, mine: "giver" },
      "Open to everyone · ",
      true,
    ],
    [
      "open, of somebody else",
      { open_to_everyone: true, mine: null },
      "Open to everyone · ",
      false,
    ],
    // Whoever has it is somebody else, so it is not the reader's alone.
    [
      "closed, of somebody else",
      { open_to_everyone: false, mine: null },
      "",
      false,
    ],
    [
      "of a private synth",
      { open_to_everyone: null, mine: "giver" },
      "",
      false,
    ],
  ])(
    "who can open it is under its name: %s",
    async (_name, task, line, turns) => {
      given(task);
      const heading = await open();
      expect(heading.parentElement!.textContent).toContain(
        `Nova · ${line}Given by you, Dec 1`,
      );
      expect(screen.queryAllByRole("switch")).toHaveLength(turns ? 1 : 0);
    },
  );

  test.each<[string, Partial<SynthTaskDetail>]>([
    ["that comes next", {}],
    ["while it waits", waiting("question")],
    ["after a start that did not happen", refusedStart],
  ])("its box names no passed time: %s", async (_name, task) => {
    given({ ...task, next_run_at: "2026-01-05T15:00:00Z" });
    await open();
    expect(box() ?? "").not.toMatch(
      /Runs next|It runs again|The next time|skipped|will not run Mon|Jan 5/,
    );
  });

  test.each<[string, Partial<SynthTaskDetail>, RegExp]>([
    ["its question", waiting("question"), /still waiting for your answer/],
    ["that it may not start", { next_blocked: "ceiling" }, /./],
    ["how it went last", {}, /^Last time: .+, done\.$/],
  ])("with a passed time the box keeps %s", async (_name, task, kept) => {
    given({ ...task, next_run_at: "2026-01-05T15:00:00Z" });
    await open();
    expect(box()).toMatch(kept);
    expect(box()).not.toContain("Jan 5");
  });

  test("closing it is sent for the task, and its page says so", async () => {
    given({ open_to_everyone: true, mine: "giver" });
    const heading = await open();
    const card = screen
      .getByRole("heading", { name: "The task" })
      .closest("section")!;
    server.timed = { ...server.timed!, open_to_everyone: false };
    fireEvent.click(within(card).getByRole("switch"));
    await waitFor(() =>
      expect(acted()).toEqual([
        {
          path: "/api/synth-tasks/count/open-to-everyone",
          body: { open: false },
        },
      ]),
    );
    await waitFor(() =>
      expect(heading.parentElement!.textContent).toContain("Nova · Only you"),
    );
    expect(within(card).getByRole("switch").getAttribute("aria-checked")).toBe(
      "false",
    );
  });

  /** From now on nothing can be read any more, only sent. */
  function unread() {
    const answer = nav.fetch.getMockImplementation()!;
    nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
      if (!init?.method || init.method === "GET") throw new Error("offline");
      return (await answer(url, init)) as Response;
    });
  }
  const turned = () =>
    screen.getAllByRole("switch")[0]!.getAttribute("aria-checked");

  test("it is somebody's alone only once the server has stored that", async () => {
    given({ open_to_everyone: true, mine: "giver" });
    const heading = await open();
    let stored!: (answer: Response) => void;
    server.answers = [new Promise((resolve) => (stored = resolve))];
    unread();
    fireEvent.click(screen.getByRole("switch"));
    await waitFor(() => expect(acted()).toHaveLength(1));
    expect(heading.parentElement!.textContent).toContain("Open to everyone");
    expect(turned()).toBe("true");
    expect(screen.queryByText(/^Only you/)).toBeNull();
    await act(async () => stored(json({})));
    await waitFor(() => expect(turned()).toBe("false"));
  });

  test.each([
    ["stored", () => json({})],
    ["with its answer lost", () => new Error("offline")],
  ])(
    "opened, %s, and not read again, nothing says that only the giver has it",
    async (_name, answer) => {
      given({ open_to_everyone: false, mine: "giver" });
      const heading = await open();
      server.answers = [answer()];
      unread();
      fireEvent.click(screen.getByRole("switch"));
      fireEvent.click(screen.getByRole("button", { name: "Open to everyone" }));
      await waitFor(() => expect(acted()).toHaveLength(1));
      await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
      expect(turned()).toBe("true");
      expect(heading.parentElement!.textContent).toContain("Open to everyone");
      expect(document.body.textContent).not.toContain("Only you");
    },
  );

  test("read before and not any more, it is not said to be the giver's alone", async () => {
    given({ open_to_everyone: false, mine: "giver" });
    const heading = await open();
    unread();
    await news();
    await waitFor(() =>
      expect(heading.parentElement!.textContent).not.toContain("Only you"),
    );
    expect(screen.queryByText(/^Only you/)).toBeNull();
  });

  test("a colleague reads the same without anything to press", async () => {
    given({}, { owner: "casey" });
    await open();
    await screen.findByText("All 40 shelves are counted.");
    for (const name of ["Edit", "More", "Request changes", "Run now"])
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(server.sent).toEqual([]);
  });

  test("one nobody has is gone", async () => {
    await start();
    expect(
      await screen.findByRole("heading", {
        name: "This task no longer exists",
      }),
    ).toBeTruthy();
  });

  test("a question goes on waiting when it was only seen", async () => {
    given({ state: "question" });
    await open();
    expect(server.sent).toEqual([]);
  });

  const paused = { status: "suspended" } as const;
  const once = {
    schedule_type: "once",
    schedule_spec: { run_at: AT },
    status: "failed",
    next_run_at: null,
  } as const;
  const skipped = {
    last: taskTime({ at: AT, state: "skipped" }),
  };
  const off = { reason: "new_owner", at: AT, previous_owner: "bo" };
  type Told = [
    string,
    Partial<SynthTaskDetail>,
    Parameters<typeof given>[1],
    RegExp,
    string[]?,
  ];
  test.each<Told>([
    [
      "withdrawn",
      { withdrawn: { by: "bo", at: AT }, acts: [] },
      {},
      /^Withdrawn by Bo Lind, .+\. ?It does not run again\. Its results stay here\.$/,
    ],
    [
      "handed over",
      { off, status: "paused", acts: ["resume"] },
      {},
      /^Off\. Bo Lind gave you Nova, and with it this task\. ?It runs again when you resume it\. Read first what it does\./,
      ["Resume"],
    ],
    [
      "taken over",
      { off: { ...off, previous_owner: null }, acts: ["resume"] },
      {},
      /^Off\. You own Nova now/,
      ["Resume"],
    ],
    [
      "off, for the one before",
      { off },
      { owner: "casey" },
      /^Off\. Nova belongs to Casey Hall now\. ?It runs again when Casey Hall/,
    ],
    [
      "off, without an owner",
      { off },
      { owner: null },
      /^Off\. Nova has no owner/,
    ],
    [
      "paused",
      { status: "paused", acts: ["resume"] },
      {},
      /^Paused\. It will not run until you resume it\./,
      ["Resume"],
    ],
    [
      "paused, for a colleague",
      { status: "paused" },
      { owner: "casey" },
      /^Paused\. It runs again when Casey Hall resumes it\.$/,
    ],
    [
      "its synth is paused",
      {},
      { synth: paused },
      /^Nova is paused, so this task does not run\. ?Resume Nova on its Settings tab\./,
    ],
    [
      "its synth is paused, for a colleague",
      {},
      { owner: "casey", synth: paused },
      /so this task does not run\. ?Only Casey Hall can resume it\.$/,
    ],
    [
      "all synths are",
      {},
      {
        synth: {
          execution: { execution: "unavailable", reason: "operator-hold" },
        },
      },
      /^Synths are paused.*, so this task does not run\. ?Times missed until then are not made up\.$/,
    ],
    [
      "skipped for a question",
      { ...skipped, state: "question" },
      {},
      /^Skipped .+\. Nova is still waiting for your answer from .+\. ?Answer below, and it goes on with that\. The next time is .+\.$/,
    ],
    [
      "skipped for a question to somebody else",
      { ...skipped, state: "question" },
      { owner: "casey" },
      /^Skipped .+\. Nova is still waiting for Casey Hall's answer from .+\. ?The next time is .+\.$/,
    ],
    [
      "skipped, and only to be resumed",
      { ...skipped, state: "answered" },
      {},
      /nobody pressed Resume\. ?Press Resume below, and it goes on with that\. The next time/,
    ],
    [
      "the same, for a colleague",
      { ...skipped, state: "changes" },
      { owner: "casey" },
      /has the changes asked for, but nobody pressed Resume\. ?The next time/,
    ],
    [
      "asks, before a time was skipped",
      { ...waiting("question") },
      {},
      /^Nova is still waiting for your answer from .+\. ?Answer below, and it goes on with that\. If this is still open [^.]+, that time is skipped\.$/,
    ],
    [
      "the same, for a colleague",
      { ...waiting("question") },
      { owner: "casey" },
      /^Nova is still waiting for Casey Hall's answer from .+\. ?If this is still open [^.]+, that time is skipped\.$/,
    ],
    [
      "answered, before a time was skipped",
      { ...waiting("answered") },
      {},
      /^Nova has the answer to its question, but nobody pressed Resume\. ?Press Resume below, and it goes on with that\. If this is still open [^.]+, that time is skipped\.$/,
    ],
    [
      "changes, before a time was skipped",
      { ...waiting("changes") },
      { owner: "casey" },
      /^Nova has the changes asked for, but nobody pressed Resume\. ?If this is still open [^.]+, that time is skipped\.$/,
    ],
    [
      "its owner may not start work, before it was tried",
      { next_blocked: "ceiling" },
      {},
      /^It will not run [^.]+\. ?Your account does not have the permission for this\. Ask an administrator\.$/,
    ],
    [
      "its owner may not start work",
      refusedStart,
      { piece: null },
      /^It did not start [^.]+\. ?Your account does not have the permission for this\. Ask an administrator\.Run now$/,
      ["Run now"],
    ],
    [
      "its owner may not start work, for a colleague",
      refusedStart,
      { owner: "casey", piece: null },
      /^It did not start [^.]+\. ?Casey Hall's account does not have the permission for this\. Only an administrator can change that\.$/,
    ],
    [
      "its owner may start work again",
      { ...refusedStart, next_blocked: null },
      { piece: null },
      /^It did not start [^.]+\. ?Your account does not have the permission for this\. Ask an administrator\. It runs again [^.]+\.Run now$/,
      ["Run now"],
    ],
    [
      "a file is gone",
      {
        state: "could_not_start",
        last: taskTime({
          at: AT,
          state: "could_not_start",
          detail: { code: "source-missing", file: "stock.csv" },
        }),
      },
      { piece: null },
      /^It did not start .+\. ?"stock\.csv" is no longer in Nova's files\. .+ It runs again .+\./,
      ["Run now"],
    ],
    [
      "a file is gone, for a colleague",
      {
        state: "could_not_start",
        last: taskTime({
          at: AT,
          state: "could_not_start",
          detail: { code: "source-missing", file: "stock.csv" },
        }),
      },
      { owner: "casey", piece: null },
      /^It did not start [^.]+\. ?"stock\.csv" is no longer in Nova's files\. It runs again [^.]+\.$/,
    ],
    [
      // The task's files have changed since: none of them is the refused one.
      "a file was not shared, and another stands in its place",
      {
        state: "could_not_start",
        last: taskTime({
          at: AT,
          state: "could_not_start",
          detail: { code: "source-not-shared" },
        }),
        sources: [
          {
            kind: "space_file",
            space_id: "d".repeat(32),
            path: "shared/report.txt",
          },
        ],
      },
      { owner: "casey", piece: null },
      /^It did not start (?!.*report\.txt).+Save the file to Nova's library first/,
    ],
    [
      "its only time came while the synth was paused",
      {
        ...once,
        state: "synth_paused",
        last: taskTime({ at: AT, state: "synth_paused" }),
      },
      { piece: null },
      /^It did not run .+, because Nova was paused\./,
      ["Run now", "Schedule it again"],
    ],
    [
      "never ran",
      { state: null, last: null },
      { piece: null },
      /^Scheduled\. It runs first .+\. ?To see what it does before then, run it once now\./,
      ["Run now"],
    ],
  ])("the box: %s", async (name, task, more, says, buttons = []) => {
    given(task, more);
    await open();
    await waitFor(() => expect(box()).toMatch(says));
    const inside = document.querySelector<HTMLElement>("[data-task-box]")!;
    expect(
      within(inside)
        .queryAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(buttons);
    const settings = within(inside).queryByRole("link");
    expect(settings?.getAttribute("href")).toBe(
      name === "its synth is paused"
        ? `/workspace/instances?instance=${NOVA}&tab=settings`
        : undefined,
    );
  });

  test("says in Chinese what keeps the next time off", async () => {
    given(waiting("question"));
    await open(undefined, "zh-CN");
    expect(box()).toMatch(
      /^Nova 仍在等待你回答.+的问题。在下方回答后，它会继续。如果到 .+ 时仍未完成，那一次会被跳过。$/,
    );
    cleanSynth();
    given(refusedStart, { piece: null });
    await open(undefined, "zh-CN");
    expect(box()).toMatch(
      /^.+ 未能开始。你的账号没有执行此操作的权限。请联系管理员。(?!将在)/,
    );
  });

  test("does not promise a failed one to run again when it cannot", async () => {
    const error = {
      state: "error",
      last: taskTime({ at: AT, state: "error" }),
    };
    given({ ...error, next_blocked: "ceiling" }, { piece: unfinished({}) });
    await open();
    expect(await screen.findByText(/It did not finish .+/)).toBeTruthy();
    expect(screen.queryByText(/It runs again/)).toBeNull();
  });

  test("speaks Chinese", async () => {
    given({ ...skipped, state: "question" });
    await open(undefined, "zh-CN");
    expect(box()).toMatch(
      /^.+ 已跳过。Nova 仍在等待你回答.+的问题。在下方回答后，它会继续。下次执行时间为 .+。$/,
    );
    expect(screen.getByRole("heading", { name: "任务" })).toBeTruthy();
  });

  const failure = (state: TaskTime["state"], more: Partial<TaskTime> = {}) => ({
    state,
    last: taskTime({ at: AT, state, ...more }),
  });
  test.each<Told>([
    [
      "an error",
      failure("error"),
      { piece: unfinished({}) },
      /It did not finish .+\. Nova stopped because of an error\. ?What Nova had done is kept in its files\. It runs again .+\./,
    ],
    [
      "too long",
      failure("time_limit", { limit_seconds: 900 }),
      { piece: unfinished({ contained: { reason: "lifecycle", at: AT } }) },
      /It did not finish .+\. It took too long\. ?Nova was still working after 15 minutes, the longest a scheduled task may take\. Give it less to do, or split it into two tasks\. It runs again/,
    ],
    [
      "the synth was paused",
      failure("paused"),
      { piece: unfinished({ contained: { reason: "lifecycle", at: AT } }) },
      /It did not finish .+\. Nova was paused while it was working\. ?It runs again/,
    ],
    [
      "nothing was reported",
      failure("no_report"),
      { piece: unfinished({ status: "succeeded" }) },
      /It did not finish .+\. ?.+ ?It runs again .+\./,
    ],
    [
      "for a colleague",
      failure("error"),
      { owner: "casey", piece: unfinished({}) },
      /Nova stopped because of an error\. ?What Nova had done is kept in its files\. It runs again .+\.$/,
    ],
    [
      "for a colleague, who can neither edit nor resume it",
      failure("no_report"),
      { owner: "casey", piece: unfinished({ status: "succeeded" }) },
      /It did not finish [^.]+\. ?Nova stopped without reporting a result or asking a question\. It goes on when Casey Hall resumes it\. ?It runs again [^.]+\.(Open the conversation)?$/,
    ],
    [
      "for a colleague, who cannot give it less",
      failure("time_limit", { limit_seconds: 900 }),
      { owner: "casey", piece: unfinished({}) },
      /It took too long\. ?Nova was still working after 15 minutes, the longest a scheduled task may take\. It runs again [^.]+\.$/,
    ],
  ])(
    "what did not finish says so at the work: %s",
    async (_name, task, more, says) => {
      server.events = [
        {
          id: "1",
          revision: 5,
          action: "attempt_settled",
          actor_id: "toni",
          created_at: AT,
          record: more!.piece,
          report: { attempt_id: more!.piece!.attempt!.id },
        },
      ];
      given(task, more);
      await open();
      await waitFor(() =>
        expect(
          document.querySelector("[data-assignment-status]")?.textContent,
        ).toMatch(says),
      );
      expect(box()).toBeUndefined();
      // As grave as any other failure, also where the synth's room was closed for it.
      if (_name === "too long")
        expect(
          document.querySelector("[data-assignment-status] section")!.className,
        ).toContain("bg-destructive/10");
      expect(!!screen.queryByRole("button", { name: /^Resume/ })).toBe(
        !_name.startsWith("for a colleague"),
      );
    },
  );
});

describe("what its owner does with it", () => {
  const more = async (name: string | RegExp) => {
    press("More");
    fireEvent.click(await screen.findByRole("button", { name }));
  };

  test("runs it now, and a lost answer is asked for again as the same act", async () => {
    given();
    server.answers = [json({}), new TypeError("offline"), json({})];
    await open();
    await waitFor(() => expect(server.sent).toHaveLength(1));
    await more(/^Run now/);
    const again = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByRole("alert").textContent).toMatch(
      /^It is not confirmed/,
    );
    fireEvent.click(again);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    const [one, other] = acted();
    expect(one!.path).toBe("/api/synth-tasks/count/run");
    expect(other).toEqual(one);
  });

  test("a lost answer is not asked for again once the page shows it was done", async () => {
    given();
    server.answers = [json({}), new TypeError("offline")];
    await open();
    await waitFor(() => expect(server.sent).toHaveLength(1));
    await more(/^Run now/);
    await screen.findByRole("button", { name: "Try again" });
    server.timed = { ...server.timed!, acts: ["change", "withdraw", "pause"] };
    await news();
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  test("a refusal says why, and nothing is asked again", async () => {
    given({ status: "paused", acts: ["change", "withdraw", "resume"] });
    server.answers = [
      json({}),
      json({ detail: "x", reason: "limit-reached", limit: 20 }, 409),
    ];
    await open();
    await waitFor(() => expect(server.sent).toHaveLength(1));
    press(/^Resume/);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("20");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(alert));
    // Resumed in another tab, it stands no longer as the refusal found it.
    server.timed = {
      ...server.timed!,
      status: "enabled",
      acts: ["change", "withdraw", "pause", "run"],
    };
    await news();
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await waitFor(() =>
      expect(document.activeElement?.textContent).toMatch(/^Runs next/),
    );
  });

  test("what another tab did first is not told as a failure", async () => {
    given();
    server.answers = [
      json({}),
      json({ detail: "x", reason: "task-withdrawn" }, 409),
    ];
    await open();
    await waitFor(() => expect(server.sent).toHaveLength(1));
    server.timed = {
      ...server.timed!,
      withdrawn: { by: "toni", at: AT },
      acts: [],
    };
    await more("Withdraw…");
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw" }));
    await waitFor(() => expect(box()).toMatch(/^Withdrawn by you, /));
    await waitFor(() => expect(acted()).toHaveLength(1));
    await act(async () => new Promise((done) => setTimeout(done, 50)));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a refusal does not come back when the work it met has ended", async () => {
    given();
    const { acts } = server.timed!;
    server.answers = [
      json({}),
      json({ detail: "x", reason: "piece-waits" }, 409),
    ];
    await open();
    await waitFor(() => expect(server.sent).toHaveLength(1));
    server.timed = {
      ...server.timed!,
      state: "waiting",
      acts: ["change", "withdraw", "pause"],
    };
    await more(/^Run now/);
    await waitFor(() => expect(acted()).toHaveLength(1));
    await act(async () => new Promise((done) => setTimeout(done, 50)));
    expect(screen.queryByRole("alert")).toBeNull();
    server.timed = { ...server.timed, state: "result", acts };
    await news();
    await waitFor(() => expect(box()).toMatch(/^Runs next/));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test.each([
    [undefined, "Resume the scheduled times", "Resume the unfinished work"],
    ["zh-CN" as const, "恢复定时执行", "恢复执行未完成的工作"],
  ])(
    "each of two buttons says what it resumes (%s)",
    async (locale, times, work) => {
      given(
        {
          status: "paused",
          state: "error",
          last: taskTime({ at: AT, state: "error" }),
          acts: ["change", "withdraw", "resume"],
        },
        { piece: unfinished({}) },
      );
      await open(undefined, locale);
      expect(await screen.findByRole("button", { name: work })).toBeTruthy();
      expect(screen.getByRole("button", { name: times })).toBeTruthy();
    },
  );

  test("withdraws it only after a question", async () => {
    given({ state: "working" }, { piece: unfinished({ status: "running" }) });
    await open();
    await more("Withdraw…");
    const asks = await screen.findByRole("dialog", {
      name: "Withdraw this task?",
    });
    expect(asks.textContent).toContain("Its results stay on this page");
    expect(asks.textContent).toContain("Nova stops working on it.");
    expect(acted()).toEqual([]);
    fireEvent.click(within(asks).getByRole("button", { name: "Withdraw" }));
    await waitFor(() =>
      expect(acted().map(({ path }) => path)).toEqual([
        "/api/synth-tasks/count/withdraw",
      ]),
    );
  });

  test("a copy opens the form with the same words", async () => {
    given();
    await open();
    await more(/^Make a copy/);
    expect(
      await screen.findByRole("heading", { name: "New scheduled task" }),
    ).toBeTruthy();
    expect(screen.getByDisplayValue("Count the shelves")).toBeTruthy();
    expect(location.search).toBe("?new=1");
  });

  test("a task made from a suggestion says whose words it holds", async () => {
    given(
      {},
      {
        piece: reported({
          suggestion: { id: "s", statement: "Count the crates" },
        }),
      },
    );
    await open();
    fireEvent.click(
      await screen.findByRole("button", { name: "New task from this" }),
    );
    expect(await screen.findByDisplayValue("Count the crates")).toBeTruthy();
    press("Start");
    await waitFor(() => expect(acted()).not.toEqual([]));
    expect(acted()[0]!.body).toMatchObject({
      words_from: {
        work_id: server.work!.id,
        suggestion: true,
        unaltered: ["words"],
      },
    });
  });

  test.each([
    ["goes on", () => new Promise<Response>(() => undefined)],
    ["fails", () => Promise.resolve(json({ detail: "x" }, 500))],
  ])(
    "a copy stays with its synth while reading the list of them %s",
    async (_how, list) => {
      const answer = nav.fetch.getMockImplementation()!;
      nav.fetch.mockImplementation((url: string, init?: RequestInit) =>
        new URL(url, "http://web.example.com").pathname ===
        "/api/agent-instances"
          ? list()
          : (answer(url, init) as Promise<Response>),
      );
      given();
      await open();
      await more(/^Make a copy/);
      const who =
        await screen.findByLabelText<HTMLSelectElement>("Who does it?");
      expect(who.selectedOptions[0]!.textContent).toBe("Nova · Shared");
      press("Schedule");
      await waitFor(() =>
        expect(acted()).toMatchObject([
          { path: "/api/synth-tasks", body: { instance_id: NOVA } },
        ]),
      );
    },
  );

  test("offers only what can be done now", async () => {
    given(
      { acts: ["change", "withdraw", "pause"] },
      { synth: { status: "suspended" } },
    );
    await open();
    press("More");
    await screen.findByRole("button", { name: "Withdraw…" });
    expect(screen.getByRole("button", { name: /^Pause/ })).toBeTruthy();
    for (const name of [/^Run now/, /^Make a copy/, /^Resume/])
      expect(screen.queryByRole("button", { name })).toBeNull();
  });
});

describe("while it is open", () => {
  const next = () => {
    const piece = reported({
      id: LATER,
      outcome: { ...reported().outcome!, statement: "Now there are 41." },
    });
    given({ key: "f".repeat(32) }, { piece });
    server.works = [reported()];
  };

  test("a newer result takes the place of the one before", async () => {
    given();
    await open();
    await screen.findByText("All 40 shelves are counted.");
    next();
    await news();
    expect(await screen.findByText("Now there are 41.")).toBeTruthy();
    expect(screen.queryByText("All 40 shelves are counted.")).toBeNull();
  });

  test("but not of what is being typed", async () => {
    given();
    await open();
    await screen.findByText("All 40 shelves are counted.");
    press("Request changes");
    const field = await screen.findByRole("textbox");
    fireEvent.change(field, { target: { value: "Count them by hand" } });
    const seen = server.sent.length;
    next();
    await news();
    const newest = await screen.findByRole("button", {
      name: "Show the newest",
    });
    expect((field as HTMLTextAreaElement).isConnected).toBe(true);
    expect((field as HTMLTextAreaElement).value).toBe("Count them by hand");
    // The newer one was not seen yet.
    expect(server.sent).toHaveLength(seen);
    fireEvent.click(newest);
    expect(await screen.findByText("Now there are 41.")).toBeTruthy();
  });
});

describe("a result once its task is withdrawn", () => {
  const LEFT =
    "The task was withdrawn, so it does not run any more. You can still copy what you typed.";
  const withdrawn = () => {
    server.timed = {
      ...server.timed!,
      withdrawn: { by: "toni", at: AT },
      acts: [],
    };
  };
  const asking = (name = "Request changes") =>
    screen.queryByRole("button", { name });
  async function typing(locale?: "zh-CN", name = "Request changes") {
    await open(undefined, locale);
    await screen.findByText("All 40 shelves are counted.");
    press(name);
    const field = await screen.findByRole<HTMLTextAreaElement>("textbox");
    fireEvent.change(field, { target: { value: "Count them by hand" } });
    return field;
  }

  test("takes no changes from whoever withdrew it on its page", async () => {
    given();
    await open();
    await screen.findByText("All 40 shelves are counted.");
    expect(asking()).toBeTruthy();
    withdrawn();
    press("More");
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw…" }));
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw" }));
    await waitFor(() => expect(box()).toMatch(/^Withdrawn by you, /));
    await waitFor(() => expect(asking()).toBeNull());
    expect(screen.getByText("All 40 shelves are counted.")).toBeTruthy();
  });

  test("closes a window in which nothing was typed, and says it in the box", async () => {
    given();
    await open();
    await screen.findByText("All 40 shelves are counted.");
    press("Request changes");
    await screen.findByRole("textbox");
    withdrawn();
    await news();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(asking()).toBeNull();
    await waitFor(() =>
      expect(document.activeElement?.textContent).toMatch(/^Withdrawn by you/),
    );
  });

  test.each([
    [undefined, "Request changes", "Cancel", LEFT],
    [
      "zh-CN",
      "要求修改",
      "取消",
      "任务已撤回，因此不会再执行。你仍可以复制已输入的内容。",
    ],
  ] as const)(
    "leaves what is being typed there to copy, and says why it cannot be sent, %s",
    async (locale, name, leave, said) => {
      given();
      const field = await typing(locale, name);
      withdrawn();
      await news();
      const dialog = await screen.findByRole("dialog");
      expect((await within(dialog).findByRole("alert")).textContent).toBe(said);
      expect(field.isConnected).toBe(true);
      expect(field.value).toBe("Count them by hand");
      expect([field.readOnly, field.disabled]).toEqual([true, false]);
      expect(within(dialog).queryByRole("button", { name })).toBeNull();
      // Nothing is sent any more, so nothing says what would come of it.
      expect(dialog.textContent).not.toMatch(
        /with the task|edit the task|随任务|编辑任务/,
      );
      expect(field.getAttribute("aria-describedby")).toBe(
        within(dialog).getByRole("alert").id,
      );
      fireEvent.click(within(dialog).getByRole("button", { name: leave }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(asking(name)).toBeNull();
      await waitFor(() =>
        expect(document.activeElement?.closest("[data-task-box]")).toBeTruthy(),
      );
    },
  );

  test("says so to whoever sent changes before the page knew", async () => {
    given();
    const field = await typing();
    server.answers = [json({ detail: "x", reason: "task-withdrawn" }, 409)];
    withdrawn();
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Send and resume" }),
    );
    await waitFor(() => expect(acted()).toHaveLength(1));
    await waitFor(() => expect(field.readOnly).toBe(true));
    expect(
      within(dialog)
        .getAllByRole("alert")
        .map(({ textContent }) => textContent),
    ).toEqual([LEFT]);
    expect(field.value).toBe("Count them by hand");
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  test("leaves the words of a window that was only closed to copy", async () => {
    given();
    await typing();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    withdrawn();
    await news();
    const field = await screen.findByRole<HTMLTextAreaElement>("textbox", {
      name: "What should change?",
    });
    expect([field.value, field.readOnly]).toEqual(["Count them by hand", true]);
    expect(screen.getByText(LEFT)).toBeTruthy();
    expect(asking()).toBeNull();
  });

  test("does not bring back what was thrown away", async () => {
    given();
    await typing();
    press("Cancel");
    withdrawn();
    await news();
    await waitFor(() => expect(asking()).toBeNull());
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  const reviewed = () =>
    given(
      { schedule_type: "once", state: "review", review_required: true },
      {
        piece: reported({
          status: "submitted",
          review_state: "pending",
          review_required: true,
        }),
      },
    );

  test("takes the focus from nobody who opens it later", async () => {
    reviewed();
    withdrawn();
    const answer = nav.fetch.getMockImplementation() as (
      ...call: unknown[]
    ) => Promise<Response>;
    let come!: () => void;
    const comes = new Promise<void>((done) => (come = done));
    nav.fetch.mockImplementation(async (...call: unknown[]) => {
      if (/\/work\/\w+$/.test(String(call[0]))) await comes;
      return answer(...call);
    });
    const heading = await open();
    await waitFor(() => expect(document.activeElement).toBe(heading));
    act(() => heading.blur());
    act(come);
    expect(await screen.findByRole("button", { name: "Accept" })).toBeTruthy();
    expect(asking()).toBeNull();
    expect(document.activeElement).toBe(document.body);
  });

  test("is still accepted where it waits for that", async () => {
    reviewed();
    await open();
    expect(await screen.findByRole("button", { name: "Accept" })).toBeTruthy();
    expect(asking()).toBeTruthy();
    withdrawn();
    await news();
    await waitFor(() => expect(asking()).toBeNull());
    let come!: (answer: Response) => void;
    const answer = nav.fetch.getMockImplementation() as (
      ...call: unknown[]
    ) => Promise<Response>;
    nav.fetch.mockImplementation((...call: unknown[]) =>
      String(call[0]).endsWith("/commands")
        ? new Promise<Response>((done) => (come = done))
        : answer(...call),
    );
    fireEvent.click(screen.getByRole("checkbox"));
    press("Accept");
    await waitFor(() =>
      expect(document.querySelector("[aria-busy=true]")).toBeTruthy(),
    );
    expect(asking()).toBeNull();
    await act(async () => come(json({ detail: "x" }, 409)));
  });
});

describe("the way back", () => {
  test("gives the focus to the row it was opened from", async () => {
    given();
    server.tasks = [server.timed!];
    await start("");
    const row = await screen.findByRole("button", { name: /^Shelves/ });
    fireEvent.click(row);
    const heading = await screen.findByRole("heading", { name: "Shelves" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    press("Scheduled tasks");
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: /^Shelves/ }),
      ),
    );
  });

  test.each([false, true])(
    "leads to the synth it was chosen at, and to its row there, the browser's own one %s",
    async (own) => {
      given();
      server.tasks = [server.timed!];
      await open(`?task=count&from=${NOVA}`);
      const tab = `/workspace/instances?instance=${NOVA}&tab=work`;
      if (!own) {
        press("Tasks");
        expect(nav.replace).toHaveBeenLastCalledWith(tab);
        cleanSynth();
      }
      window.history.replaceState(null, "", tab);
      if (own) cleanSynth();
      server.tasks = [{ ...server.timed!, id: "count" }];
      await act(
        async () =>
          void renderSynth(
            <WorkPanel
              instance={server.synths[0] as SynthDetail}
              canRead
              canActivate
              canStop
              canWrite
              lifecyclePending={false}
            />,
          ),
      );
      const row = await screen.findByRole("button", { name: /^Shelves/ });
      await waitFor(() => expect(document.activeElement).toBe(row));
      fireEvent.click(row);
      expect(nav.push).toHaveBeenLastCalledWith(
        `/workspace/scheduled-tasks?task=count&from=${NOVA}`,
      );
    },
  );

  test("from its history leads to the page again", async () => {
    given();
    await open();
    await screen.findByText("All 40 shelves are counted.");
    press("History");
    expect(location.search).toBe("?task=count&assignment=history");
    expect(screen.queryByRole("heading", { name: "The task" })).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "The task" })[0]!);
    expect(
      await screen.findByRole("heading", { name: "Shelves" }),
    ).toBeTruthy();
  });
});

test("work without a time can be copied, too", async () => {
  given({}, { piece: null });
  server.work = reported();
  server.tasks = [];
  const at = (rest: string) =>
    `/workspace/instances?instance=${NOVA}&tab=work${rest}`;
  window.history.replaceState(null, "", at(`&work=${PIECE}`));
  await act(
    async () =>
      void renderSynth(
        <Follow>
          {() => {
            const params = new URLSearchParams(location.search);
            return (
              <WorkPanel
                instance={server.synths[0] as SynthDetail}
                canRead
                canActivate
                canStop
                canWrite
                initialWork={params.get("work")}
                view={params.get("assignment") as "new" | null}
                lifecyclePending={false}
              />
            );
          }}
        </Follow>,
      ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Make a copy" }));
  expect(await screen.findByRole("heading", { name: "New task" })).toBeTruthy();
  expect(screen.getByDisplayValue("Count the shelves")).toBeTruthy();
});
