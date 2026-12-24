import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";

const nav = rs.hoisted(() => ({ push: rs.fn(), fetch: rs.fn() }));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: nav.push }) }));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "toni",
      permissions: ["agents:read", "agents:write", "runs:create"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id === "casey" ? "Casey Hall" : null),
}));

import { TaskForm } from "@/components/workspace/tasks/task-form";
import type { WorkRecord } from "@/core/agent-instances/api";
import { copyOf, type Basis } from "@/core/synth-tasks/form";

import { workRecord } from "../../../../fixtures/agent-work";
import { ownTask, synthTaskDetail } from "../../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";
import { json, nova, NOVA, serve, server } from "../../../helpers/task-server";

beforeEach(() => serve(nav.fetch));
afterEach(() => {
  cleanSynth();
  rs.clearAllMocks();
});

async function edit(
  basis: Basis,
  locale: "en-US" | "zh-CN" = "en-US",
  cancel: () => void = rs.fn(),
) {
  const given = rs.fn();
  const showCurrent = rs.fn();
  const showAll = rs.fn();
  if (basis.kind === "timed") server.timed ??= basis.task;
  if (basis.kind === "work") server.work ??= basis.record;
  await act(
    async () =>
      void renderSynth(
        <TaskForm
          editing={basis}
          synth={basis.kind === "own" ? undefined : nova}
          cancel={cancel}
          backRef={createRef()}
          onGiven={given}
          showCurrent={showCurrent}
          showAll={showAll}
        />,
        locale,
      ),
  );
  return { given, showCurrent, showAll };
}
const words = () => screen.getByLabelText<HTMLTextAreaElement>(/^What should/);
const type = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const FIXED =
  "This can't be changed. To give it to someone else, use Make a copy.";
const work = (overrides: Partial<WorkRecord> = {}): WorkRecord => ({
  ...workRecord(),
  attempt: null,
  ...overrides,
});
const file = {
  kind: "space_file" as const,
  space_id: "home-1",
  path: "lists/stock.csv",
};

const kinds: [string, Basis][] = [
  ["the assistant's", { kind: "own", task: ownTask() }],
  [
    "a chat's, with an interval and an end",
    {
      kind: "own",
      task: ownTask({
        title: "Shelves",
        own_name: true,
        schedule_type: "interval",
        schedule_spec: { minutes: 90 },
        end_at: "2027-01-01T00:00:00Z",
        context_mode: "reuse_thread",
        thread_id: "thread-1",
      }),
    },
  ],
  [
    "an odd clock",
    {
      kind: "own",
      task: ownTask({ schedule_spec: { cron: "7,22 5-9 * * 1,3" } }),
    },
  ],
  ["a synth's", { kind: "timed", task: synthTaskDetail({ sources: [file] }) }],
  [
    "a synth's without a time",
    {
      kind: "work",
      record: work({
        priority: "high",
        due_at: "2026-11-02T17:00:00Z",
        sources: [file, { kind: "unavailable" }],
      }),
    },
  ],
];
test.each(kinds)("opened and saved, %s is left alone", async (_, basis) => {
  const { given } = await edit(basis);
  expect(
    screen.getByRole("heading", { level: 1, name: "Edit the task" }),
  ).toBeTruthy();
  expect(screen.queryByRole("radio", { name: "Now" })).toBeNull();
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent).toEqual([]);
});

test("who does it stands there and is not a choice", async () => {
  await edit({ kind: "timed", task: synthTaskDetail() });
  expect(await screen.findByText("Nova · Shared")).toBeTruthy();
  expect(screen.getByText(FIXED)).toBeTruthy();
  expect(screen.queryByRole("combobox", { name: "Who does it?" })).toBeNull();
});

test.each([
  [undefined, null],
  [false, /^Only you can open this task/],
  [true, /^Everyone who can use Nova/],
])(
  "a task whose switch is %s says who can open it only when that is known",
  async (open_to_everyone, line) => {
    await edit({ kind: "timed", task: synthTaskDetail({ open_to_everyone }) });
    expect(screen.getByText(/^Nova remembers what it learns/)).toBeTruthy();
    if (line) expect(screen.getByText(line)).toBeTruthy();
    else expect(screen.queryByText(/can open this task/)).toBeNull();
  },
);

const SWITCH = "/api/synth-tasks/count/open-to-everyone";
const own = (open_to_everyone: boolean): Basis => ({
  kind: "timed",
  task: synthTaskDetail({ open_to_everyone, mine: "giver" }),
});
const control = () => screen.getByRole("switch");
const isOn = () => control().getAttribute("aria-checked");
const paths = () => server.sent.map(({ path }) => path);

test("somebody else's task has no switch", async () => {
  await edit({
    kind: "timed",
    task: synthTaskDetail({ open_to_everyone: true, mine: null }),
  });
  expect(screen.queryByRole("switch")).toBeNull();
});

test("opening it asks first and is done only by saving", async () => {
  const { given } = await edit(own(false));
  fireEvent.click(control());
  expect(
    screen.getByRole("dialog", { name: "Open to everyone?" }),
  ).toBeTruthy();
  press("Cancel");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(isOn()).toBe("false");
  fireEvent.click(control());
  press("Open to everyone");
  await waitFor(() => expect(isOn()).toBe("true"));
  expect(
    screen
      .getAllByRole("status")
      .some(({ textContent }) =>
        textContent?.startsWith("Everyone who can use Nova"),
      ),
  ).toBe(true);
  expect(server.sent).toEqual([]);
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent).toEqual([{ path: SWITCH, body: { open: true } }]);
});

test("turned on again, a task that was open asks nothing and sends nothing", async () => {
  const { given } = await edit(own(true));
  fireEvent.click(control());
  expect(isOn()).toBe("false");
  fireEvent.click(control());
  expect(screen.queryByRole("dialog")).toBeNull();
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent).toEqual([]);
});

test("it is closed before its new words are saved", async () => {
  const { given } = await edit(own(true));
  type(words(), "Count the boxes.");
  fireEvent.click(control());
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(paths()).toEqual([SWITCH, "/api/synth-tasks/count"]);
});

test("it is not opened when its new words are refused", async () => {
  server.answers = [json({ detail: "x" }, 404)];
  await edit(own(false));
  type(words(), "Count the boxes.");
  fireEvent.click(control());
  press("Open to everyone");
  press("Save");
  await screen.findByRole("alert");
  expect(paths()).toEqual(["/api/synth-tasks/count"]);
});

test("words that were saved are not sent again when only opening it failed", async () => {
  server.answers = [
    json({ ...synthTaskDetail(), objective: "Count the boxes." }),
    json({ detail: "x" }, 409),
  ];
  const { given } = await edit(own(false));
  type(words(), "Count the boxes.");
  fireEvent.click(control());
  press("Open to everyone");
  press("Save");
  await screen.findByRole("alert");
  expect(given).not.toHaveBeenCalled();
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(paths()).toEqual(["/api/synth-tasks/count", SWITCH, SWITCH]);
});

const UNOPENED = "Your changes are saved. It isn't open to everyone yet.";
/** The words are taken, and the switch behind them is not. */
async function savedNotOpened(locale?: "en-US" | "zh-CN") {
  const cancel = rs.fn();
  const stored = synthTaskDetail({
    objective: "Count the boxes.",
    revision: 5,
    open_to_everyone: false,
    mine: "giver",
  });
  server.answers = [json(stored), json({ detail: "x" }, 409)];
  const { given } = await edit(own(false), locale, cancel);
  type(document.querySelector("textarea")!, "Count the boxes.");
  fireEvent.click(control());
  press(locale === "zh-CN" ? "对所有人开放" : "Open to everyone");
  server.timed = stored;
  press(locale === "zh-CN" ? "保存" : "Save");
  const alert = await screen.findByRole("alert");
  return { given, cancel, alert };
}

test("words saved without the opening are told as saved, and leaving asks nothing", async () => {
  const { cancel, alert } = await savedNotOpened();
  expect(alert.textContent).toBe(UNOPENED);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy(),
  );
  press("Cancel");
  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the same in Chinese", async () => {
  const { alert } = await savedNotOpened("zh-CN");
  expect(alert.textContent).toBe("你的更改已保存，但尚未对所有人开放。");
});

test("after that, the words of before can be put back", async () => {
  const { given } = await savedNotOpened();
  type(words(), synthTaskDetail().objective);
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent[2]).toMatchObject({
    path: "/api/synth-tasks/count",
    body: { objective: synthTaskDetail().objective, revision: 5 },
  });
  expect(paths()[3]).toBe(SWITCH);
});

test("closed, refused and turned on again, it is opened again", async () => {
  server.answers = [
    json({}),
    json({ detail: "x", reason: "task-changed" }, 409),
  ];
  const { given } = await edit(own(true));
  type(words(), "Count the boxes.");
  fireEvent.click(control());
  press("Save");
  await screen.findByText(/^This task changed while/);
  server.timed = synthTaskDetail({ open_to_everyone: false, mine: "giver" });
  fireEvent.click(control());
  // It is closed by now, so this asks.
  press("Open to everyone");
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent.at(-1)).toEqual({ path: SWITCH, body: { open: true } });
});

test("leaving after only the closing was stored says that it was", async () => {
  server.answers = [json({}), json({ detail: "x" }, 422)];
  await edit(own(true));
  type(words(), "Count the boxes.");
  fireEvent.click(control());
  press("Save");
  await screen.findByRole("alert");
  press("Cancel");
  expect((await screen.findByRole("dialog")).textContent).toContain(
    "This task is no longer open to everyone; that is saved. What else you changed is not kept.",
  );
});

test("opened elsewhere meanwhile, new words wait until the person knows", async () => {
  const { given } = await edit(own(false));
  type(words(), "Count the boxes.");
  server.timed = synthTaskDetail({ open_to_everyone: true, mine: "giver" });
  press("Save");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This task was opened to everyone in the meantime. Save again if they may see your changes, or turn the switch off first.",
  );
  expect(server.sent).toEqual([]);
  expect(isOn()).toBe("true");
  expect(words().value).toBe("Count the boxes.");
  fireEvent.click(control());
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(paths()).toEqual([SWITCH, "/api/synth-tasks/count"]);
});

test("closed elsewhere meanwhile, it is told before saving, for work without a time, too", async () => {
  const record = work({ open_to_everyone: true, mine: "giver" });
  const { given } = await edit({ kind: "work", record });
  type(words(), "Count the boxes.");
  server.work = { ...record, open_to_everyone: false };
  press("Save");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This task was closed to others in the meantime. Save again to keep your changes.",
  );
  expect(isOn()).toBe("false");
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(paths()).toHaveLength(1);
});

test("work without a time has the switch, too", async () => {
  const record = work({ open_to_everyone: true, mine: "giver" });
  const { given } = await edit({ kind: "work", record });
  fireEvent.click(control());
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent).toEqual([
    {
      path: `/api/agent-instances/${record.instance_id}/work/${record.id}/open-to-everyone`,
      body: { open: false },
    },
  ]);
});

test("without a synth nothing is said about who", async () => {
  server.synths = [];
  await edit({ kind: "own", task: ownTask() });
  expect(screen.queryByText(FIXED)).toBeNull();
});

test("only what was changed is sent, to the task it is", async () => {
  await edit({ kind: "timed", task: synthTaskDetail() });
  type(words(), "Count the boxes.");
  press("Save");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  const { operation_id, ...body } = server.sent[0]!.body;
  expect(operation_id).toBeTruthy();
  expect(server.sent[0]!.path).toBe("/api/synth-tasks/count");
  expect(body).toEqual({ objective: "Count the boxes.", revision: 4 });
});

test("work without a time has no question about it, and its date can go", async () => {
  await edit({
    kind: "work",
    record: work({ due_at: "2026-11-02T17:00:00Z", priority: "high" }),
  });
  expect(screen.queryByRole("radio", { name: "Repeats" })).toBeNull();
  expect(screen.getByText("Priority: High")).toBeTruthy();
  expect(screen.getByText(/^Due Nov 2, 2026/)).toBeTruthy();
  press("Remove the due date");
  expect(screen.queryByText(/^Due/)).toBeNull();
  // The control before it: there is none behind it.
  expect(document.activeElement?.textContent).toBe("Add a file");
  press("Save");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body).toMatchObject({
    action: "edit",
    due_at: null,
    expected_revision: 5,
    expected_assignment_revision: 2,
  });
  expect(server.sent[0]!.body).not.toHaveProperty("priority");
});

test("a name of its own can be changed and not emptied", async () => {
  await edit({
    kind: "own",
    task: ownTask({ title: "Shelves", own_name: true }),
  });
  const name = screen.getByLabelText<HTMLInputElement>("Name");
  type(name, " ");
  press("Save");
  await waitFor(() => expect(document.activeElement).toBe(name));
  expect(server.sent).toHaveLength(0);
  type(name, "Boxes");
  press("Save");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body).toEqual({ title: "Boxes" });
});

test("a task named after its words shows no name", async () => {
  await edit({ kind: "own", task: ownTask() });
  expect(screen.queryByLabelText("Name")).toBeNull();
});

test("what a chat set about the end is told and stays", async () => {
  await edit({ kind: "own", task: ownTask({ max_runs: 3 }) });
  expect(screen.getByText(/^What this task stops at was set/)).toBeTruthy();
});

test("somebody else's change is told, and the next try goes through", async () => {
  server.answers = [json({ detail: "x", reason: "task-changed" }, 409)];
  server.timed = synthTaskDetail({ revision: 7, success_criteria: "All." });
  const { given } = await edit({ kind: "timed", task: synthTaskDetail() });
  type(words(), "Count the boxes.");
  press("Save");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This task changed while you were reading it. Save again to keep your changes.",
  );
  expect(words().value).toBe("Count the boxes.");
  press("Save");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  // The other person's change is not in it, so it stays.
  expect(server.sent[1]!.body).toMatchObject({
    objective: "Count the boxes.",
    revision: 7,
  });
  expect(server.sent[1]!.body).not.toHaveProperty("success_criteria");
});

test("a synth's task that is gone when it is saved is told", async () => {
  server.answers = [json({ detail: "x" }, 404)];
  await edit({ kind: "timed", task: synthTaskDetail() });
  type(words(), "Count the boxes.");
  press("Save");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This task can't be saved any more. It was removed, or you can no longer open it. Copy what you want to keep.",
  );
  expect(words().value).toBe("Count the boxes.");
});

test("a task that is gone leads to all of them", async () => {
  server.answers = [
    json({ detail: { code: "task_not_found", message: "x", params: {} } }, 404),
  ];
  const { showAll } = await edit({ kind: "own", task: ownTask() });
  type(words(), "Count the boxes.");
  press("Save");
  fireEvent.click(
    await screen.findByRole("button", { name: "Show all tasks" }),
  );
  await waitFor(() => expect(showAll).toHaveBeenCalledTimes(1));
});

test("a date that is over asks for another one", async () => {
  await edit({
    kind: "own",
    task: ownTask({
      schedule_type: "once",
      schedule_spec: { run_at: "2026-01-01T08:00:00" },
      status: "completed",
    }),
  });
  expect(
    screen.getByRole("heading", { level: 1, name: "Schedule it again" }),
  ).toBeTruthy();
  press("Schedule");
  await waitFor(() =>
    expect(document.activeElement?.getAttribute("aria-invalid")).toBe("true"),
  );
  expect(server.sent).toHaveLength(0);
});

test("files that cannot be seen go only when the person takes them away", async () => {
  await edit({
    kind: "work",
    record: work({ sources: [file, { kind: "unavailable" }] }),
  });
  press("Remove stock.csv");
  expect(document.activeElement?.getAttribute("aria-label")).toBe(
    "Remove Source unavailable",
  );
  press("Save");
  expect(
    await screen.findByText(/^This task also uses files you cannot open/),
  ).toBeTruthy();
  expect(server.sent).toHaveLength(0);
  press("Remove Source unavailable");
  press("Save");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body.sources).toEqual([]);
});

test("a copy is a new task with everything filled in", async () => {
  const given = rs.fn();
  await act(
    async () =>
      void renderSynth(
        <TaskForm
          scheduled
          start={copyOf({
            kind: "timed",
            task: synthTaskDetail({
              name: "Shelves",
              own_name: true,
              success_criteria: "All of them.",
              sources: [file],
            }),
          })}
          synth={nova}
          cancel={rs.fn()}
          backRef={createRef()}
          onGiven={given}
        />,
      ),
  );
  const who = await screen.findByLabelText<HTMLSelectElement>("Who does it?");
  expect(who.value).toBe(NOVA);
  expect(screen.queryByLabelText("Name")).toBeNull();
  press("Schedule");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent[0]).toMatchObject({
    path: "/api/synth-tasks",
    body: {
      instance_id: NOVA,
      objective: "Count the shelves",
      success_criteria: "All of them.",
      sources: [file],
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * 1" },
    },
  });
});

test("files of a conversation go along with now, and not with a time", async () => {
  await act(
    async () =>
      void renderSynth(
        <TaskForm
          start={{
            who: NOVA,
            when: "now",
            words: "Count the shelves.",
            beside: {
              [NOVA]: { copied: { thread_id: "t", paths: ["outputs/a.txt"] } },
            },
          }}
          synth={nova}
          cancel={rs.fn()}
          backRef={createRef()}
          onGiven={rs.fn()}
        />,
      ),
  );
  expect(screen.getByText("a.txt")).toBeTruthy();
  fireEvent.click(await screen.findByRole("radio", { name: "Repeats" }));
  press("Schedule");
  expect(
    await screen.findByText(/^Files from a conversation can only go/),
  ).toBeTruthy();
  expect(server.sent).toHaveLength(0);
  fireEvent.click(screen.getByRole("radio", { name: "Now" }));
  press("Start");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body.conversation_files).toEqual({
    thread_id: "t",
    paths: ["outputs/a.txt"],
  });
});

test("the form for a change speaks Chinese", async () => {
  await edit({ kind: "timed", task: synthTaskDetail() }, "zh-CN");
  expect(
    await screen.findByText("此项无法更改。要交给别人，请使用“创建副本”。"),
  ).toBeTruthy();
});
