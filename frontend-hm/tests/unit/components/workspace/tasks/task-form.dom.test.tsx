import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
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
import type { SynthView } from "@/core/agent-instances/synths";
import type { TaskDraft } from "@/core/synth-tasks/form";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const NOVA = "a".repeat(32);
const VEGA = "b".repeat(32);
const RIGEL = "c".repeat(32);
const nova = synthView({ id: NOVA, name: "Nova", owner_id: "toni" });
const vega = synthView({
  id: VEGA,
  name: "Vega",
  owner_id: "casey",
  access: "shared",
});
const rigel = synthView({
  id: RIGEL,
  name: "Rigel",
  owner_id: "toni",
  sharing: "private",
});

type Answer = Response | Error | Promise<Response>;
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });
const server = {
  synths: [] as SynthView[],
  connections: {} as Record<string, unknown[]>,
  policy: undefined as unknown,
  answers: [] as Answer[],
  sent: [] as { path: string; body: Record<string, unknown> }[],
};

beforeEach(() => {
  Object.assign(server, {
    synths: [nova, vega, rigel],
    connections: {},
    policy: { review_required: true },
    answers: [],
    sent: [],
  });
  nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const { pathname } = new URL(url, "http://web.example.com");
    if (init?.method === "POST") {
      server.sent.push({
        path: pathname,
        body: JSON.parse(init.body as string) as Record<string, unknown>,
      });
      const answer = server.answers.shift();
      if (answer instanceof Error) throw answer;
      return answer ?? json({ id: "task-1", instance_id: NOVA }, 201);
    }
    if (pathname === "/api/features")
      return json({
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
        },
        synth_tasks: true,
      });
    if (pathname === "/api/agent-instances")
      return json({ instances: server.synths });
    const [, id, part] =
      /^\/api\/agent-instances\/(\w+)\/(\w+)$/.exec(pathname) ?? [];
    if (part === "connections")
      return json({ connections: server.connections[id!] ?? [] });
    if (part === "definition")
      return json({ settings: { work_policy: server.policy } });
    throw new Error(`Unexpected ${pathname}`);
  });
  sessionStorage.clear();
});
afterEach(() => {
  cleanSynth();
  rs.clearAllMocks();
});

async function open(
  start: Partial<TaskDraft> & Pick<TaskDraft, "who" | "when"> = {
    who: null,
    when: "repeats",
  },
  locale: "en-US" | "zh-CN" = "en-US",
) {
  const given = rs.fn();
  const cancel = rs.fn();
  await act(
    async () =>
      void renderSynth(
        <TaskForm
          scheduled={start.who === null}
          start={start}
          synth={server.synths.find(({ id }) => id === start.who)}
          cancel={cancel}
          backRef={createRef()}
          onGiven={given}
        />,
        locale,
      ),
  );
  if (server.synths.length) await screen.findByRole("option", { name: "Nova" });
  return { given, cancel };
}
const words = () => screen.getByLabelText<HTMLTextAreaElement>(/^What should/);
const who = () => screen.getByLabelText<HTMLSelectElement>("Who does it?");
const type = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const pick = (name: string) =>
  fireEvent.click(screen.getByRole("radio", { name }));
const box = () => screen.getByTestId("schedule-preview").textContent;
const once = () => server.sent[0]!;

test("each way to combine who and when is sent as the box said", async () => {
  const { given } = await open();
  expect(document.activeElement?.textContent).toBe("New scheduled task");
  type(words(), "Count the shelves.");
  expect(box()).toMatch(
    /^Runs every Monday at 8:00 AM, .+\. First: .+\.The answer is a new conversation in Chats each time\.$/,
  );
  press("Schedule");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(once()).toMatchObject({
    path: "/api/scheduled-tasks",
    body: {
      prompt: "Count the shelves.",
      done_when: null,
      context_mode: "fresh_thread_per_run",
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * 1" },
    },
  });
  expect(once().body.operation_id).toMatch(/^[0-9a-f]{32}$/);
  expect(once().body).not.toHaveProperty("title");
});

test("a synth once and repeating", async () => {
  const { given } = await open();
  type(words(), "Count the shelves.");
  type(who(), NOVA);
  expect(box()).toMatch(/Each result waits in Attention until you open it\.$/);
  press("Schedule");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(once()).toMatchObject({
    path: "/api/synth-tasks",
    body: { instance_id: NOVA, schedule_spec: { cron: "0 8 * * 1" } },
  });
  pick("Once");
  type(screen.getByLabelText("Day"), "2035-04-17");
  type(screen.getByLabelText("Time"), "09:00");
  expect(box()).toMatch(
    /^Runs Tuesday, Apr 17, 2035 at 9:00 AM, .+\.You review the result before it counts as done\.$/,
  );
  press("Schedule");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(2));
  expect(server.sent[1]!.body.schedule_type).toBe("once");
});

test("now is one press, one task and one start", async () => {
  const work = { id: "f".repeat(32), instance_id: NOVA };
  server.answers = [json({ work, refused: null }, 201)];
  const { given } = await open({ who: NOVA, when: "now" });
  expect(document.activeElement?.textContent).toBe("New task");
  expect(
    screen.getByText(
      "Nova starts at once. You review the result before it counts as done.",
    ),
  ).toBeTruthy();
  type(words(), "Count the shelves.");
  press("Start");
  fireEvent.submit(screen.getByTestId("task-form"));
  await waitFor(() =>
    expect(given).toHaveBeenCalledWith({ kind: "start", work, refused: null }),
  );
  expect(server.sent).toHaveLength(1);
  expect(once().path).toBe(`/api/agent-instances/${NOVA}/work/start`);
});

test("somebody it is shared with can only start it at once", async () => {
  await open({ who: VEGA, when: "now" });
  expect(
    screen.getByText("Now. Only Casey Hall can set times for Vega."),
  ).toBeTruthy();
  expect(screen.queryByRole("radio", { name: "Repeats" })).toBeNull();
  type(words(), "Count the shelves.");
  press("Start");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(once().path).toBe(`/api/agent-instances/${VEGA}/work/start`);
  expect(once().body).not.toHaveProperty("review_required");
});

test("the lines say who sees it and what can be used", async () => {
  const given = { given: true, reason: null, host: "x", can_give: true };
  server.connections = {
    [NOVA]: [
      { ...given, id: "1", name: "QuickBooks" },
      { ...given, id: "2", name: "Gmail" },
      { ...given, id: "3", name: "Slack", given: false },
      { ...given, id: "4", name: "Notion", reason: "needs-reconnect" },
      { ...given, id: "5", name: "Asana" },
    ],
    [VEGA]: [{ name: "Gmail" }],
  };
  await open();
  const lines = () =>
    document.getElementById(who().getAttribute("aria-describedby")!)!
      .textContent;
  expect(lines()).toBe(
    "Only you see this task and its results. It cannot ask you anything." +
      "HartMesh can use what your chats use: your files, the web and your company's connections.",
  );
  type(who(), NOVA);
  await waitFor(() =>
    expect(lines()).toBe(
      "Everyone Nova is shared with, now or later, sees this task, its questions and its results. Questions come to you." +
        "Nova can use Asana, Gmail, and QuickBooks.",
    ),
  );
  const heard = () =>
    screen.getAllByRole("status").find((node) => node.matches(".sr-only"))!
      .textContent;
  await waitFor(() =>
    expect(heard()).toMatch(/^Everyone Nova .+QuickBooks\.$/),
  );
  type(who(), RIGEL);
  await waitFor(() =>
    expect(heard()).toBe(
      "Only you see this task and its results. Questions come to you.",
    ),
  );
  expect(lines()).toBe(heard());
  type(who(), VEGA);
  await waitFor(() =>
    expect(lines()).toBe(
      "Everyone Vega is shared with, now or later, sees this task, its questions and its results. Questions go to Casey Hall, who reviews the result." +
        "Vega can use Gmail.",
    ),
  );
});

test("a brief that says nothing about it asks for a review", async () => {
  server.policy = undefined;
  await open({ who: VEGA, when: "now" });
  expect(
    await screen.findByText(/Casey Hall, who reviews the result\.$/),
  ).toBeTruthy();
});

test.each([
  ["en-US", /Questions go to Casey Hall\.$/, /reviews/],
  ["zh-CN", /它会向 Casey Hall 提问。$/, /审核/],
] as const)(
  "no owner is said to review what the brief leaves unreviewed, in %s",
  async (locale, ending, review) => {
    server.policy = { review_required: false };
    await open(undefined, locale);
    type(screen.getAllByRole("combobox")[0]!, VEGA);
    const heard = () =>
      screen.getAllByRole("status").find((node) => node.matches(".sr-only"))!
        .textContent;
    await waitFor(() => expect(heard()).toMatch(ending));
    expect(screen.queryByText(review)).toBeNull();
  },
);

test("choosing somebody else and going back loses nothing", async () => {
  await open();
  type(words(), "Count the shelves.");
  type(screen.getByLabelText("How often"), "hourly");
  type(screen.getByLabelText("Minutes past the hour"), "15");
  press("Details");
  type(screen.getByLabelText(/^How will you know/), "All forty.");
  pick("The same conversation every time");

  type(who(), NOVA);
  const often = screen.getByLabelText<HTMLSelectElement>("How often");
  expect(often.value).toBe("daily");
  expect([...often.options].map((option) => option.value)).toEqual([
    "daily",
    "weekly",
    "monthly",
  ]);
  expect(box()).toMatch(/^Runs every day at 8:00 AM/);
  expect(screen.queryByText("Where it answers")).toBeNull();
  type(who(), VEGA);
  expect(screen.queryByRole("radio")).toBeNull();
  type(who(), "");

  expect(words().value).toBe("Count the shelves.");
  expect(box()).toMatch(/^Runs every hour at 15 minutes past/);
  expect(
    screen.getByLabelText<HTMLTextAreaElement>(/^How will you know/).value,
  ).toBe("All forty.");
  expect(
    screen.getByRole("radio", { name: "The same conversation every time" }),
  ).toHaveProperty("checked", true);
});

test("synths that cannot take work stand there and cannot be chosen", async () => {
  server.synths = [
    nova,
    { ...rigel, status: "suspended" },
    { ...vega, owner_id: null },
  ];
  await open();
  const options = within(who()).getAllByRole<HTMLOptionElement>("option");
  expect(options.map((item) => [item.textContent, item.disabled])).toEqual([
    ["HartMesh", false],
    ["Nova", false],
    ["Rigel (paused)", true],
    ["Vega (no owner)", true],
  ]);
});

test("without a synth nobody is asked who does it", async () => {
  server.synths = [];
  await open();
  await waitFor(() => expect(nav.fetch).toHaveBeenCalled());
  expect(screen.queryByLabelText("Who does it?")).toBeNull();
  expect(screen.getByText(/^Only you see this task/)).toBeTruthy();
});

test("the field that is missing gets the focus and nothing is sent", async () => {
  await open();
  press("Schedule");
  expect(screen.getByText("Say what should be done.")).toBeTruthy();
  expect(document.activeElement).toBe(words());
  type(words(), "Count the shelves.");
  press("Monday");
  press("Schedule");
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Monday" }),
  );
  press("Monday");
  press("Details");
  pick("The same conversation every time");
  press("Details");
  press("Schedule");
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Choose a conversation" }),
  );
  expect(server.sent).toHaveLength(0);
});

test("words a synth cannot take are kept, and the field says so", async () => {
  await open();
  const long = "x".repeat(4097);
  type(words(), long);
  expect(screen.queryByText(/4,096/)).toBeNull();
  type(who(), NOVA);
  expect(
    screen.getByText(
      "Nova can take up to 4,096 characters. Shorten this, or put the rest in a file.",
    ),
  ).toBeTruthy();
  expect(words().value).toBe(long);
  press("Schedule");
  expect(document.activeElement).toBe(words());
  expect(server.sent).toHaveLength(0);
});

test("a lost answer is asked for again with the same request", async () => {
  server.answers = [
    new TypeError("offline"),
    json({ detail: "late" }, 504),
    json({ work: { id: "w", instance_id: NOVA }, refused: null }, 201),
  ];
  const { given } = await open({ who: NOVA, when: "now" });
  type(words(), "Count the shelves.");
  press("Start");
  const said = await screen.findByRole("alert");
  expect(said.textContent).toMatch(/^It is not confirmed/);
  expect(document.activeElement).toBe(said);
  expect(words().closest("fieldset")).toHaveProperty("disabled", true);
  press("Try again");
  await waitFor(() => expect(server.sent).toHaveLength(2));
  await screen.findByRole("alert");
  press("Try again");
  await waitFor(() => expect(given).toHaveBeenCalledTimes(1));
  expect(server.sent[1]).toEqual(server.sent[0]);
  expect(server.sent[2]).toEqual(server.sent[0]);
});

test("a synth paused meanwhile is named where it was chosen", async () => {
  server.answers = [
    json({ detail: "Paused", reason: "agent-not-active" }, 409),
  ];
  await open({ who: NOVA, when: "now" });
  type(words(), "Count the shelves.");
  server.synths = [{ ...nova, status: "suspended" }, vega];
  press("Start");
  expect(
    await screen.findByText("Nova is paused. Resume it on the Settings tab."),
  ).toBeTruthy();
  expect(document.activeElement).toBe(who());
  expect(words().value).toBe("Count the shelves.");
  type(who(), VEGA);
  press("Start");
  await waitFor(() => expect(server.sent).toHaveLength(2));
  expect(server.sent[1]!.body.operation_id).not.toBe(once().body.operation_id);
});

test("a synth taken away or handed on meanwhile is named, too", async () => {
  const away = () => json({ detail: "Gone", reason: "unavailable" }, 404);
  const handed = () => json({ detail: "No", reason: "not-owner" }, 403);
  server.answers = [handed(), away()];
  await open({ who: NOVA, when: "repeats" });
  type(words(), "Count the shelves.");
  server.synths = [{ ...nova, access: "shared", owner_id: "casey" }];
  press("Schedule");
  expect(
    await screen.findByText("Only Nova's owner can do this. Ask Casey Hall."),
  ).toBeTruthy();
  expect(
    screen.getByText("Now. Only Casey Hall can set times for Nova."),
  ).toBeTruthy();
  server.synths = [];
  press("Start");
  expect(
    await screen.findByText("Nova is not available to you any more."),
  ).toBeTruthy();
  expect(words().value).toBe("Count the shelves.");
});

test("one task too many is said above the buttons", async () => {
  server.answers = [
    json({ detail: "Too many", reason: "limit-reached", limit: 20 }, 409),
  ];
  await open({ who: NOVA, when: "repeats" });
  type(words(), "Count the shelves.");
  press("Schedule");
  const said = await screen.findByRole("alert");
  expect(said.textContent).toMatch(/You have 20 active scheduled tasks/);
  expect(document.activeElement).toBe(said);
});

test("a file that is gone opens the details", async () => {
  server.answers = [
    json({ detail: "x", reason: "source-missing", file: "stock.csv" }, 409),
  ];
  const { cancel } = await open({ who: NOVA, when: "now" });
  type(words(), "Count the shelves.");
  press("Start");
  expect(await screen.findByText(/^stock\.csv is not there/)).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Details" }).ariaExpanded ??
      screen
        .getByRole("button", { name: "Details" })
        .getAttribute("aria-expanded"),
  ).toBe("true");
  expect(cancel).not.toHaveBeenCalled();
});

test("the brief decides whether the review and a responsibility are asked for", async () => {
  await open({ who: NOVA, when: "now" });
  press("Details");
  expect(screen.queryByRole("checkbox")).toBeNull();
  cleanSynth();
  server.policy = {
    review_required: false,
    responsibilities: [{ key: "stock", label: "Stock" }],
  };
  await open({ who: NOVA, when: "now" });
  expect(await screen.findByText("Nova starts at once.")).toBeTruthy();
  press("Details");
  fireEvent.click(screen.getByRole("checkbox"));
  expect(screen.getByText(/You review the result/)).toBeTruthy();
  type(screen.getByLabelText("Responsibility"), "stock");
  type(words(), "Count the shelves.");
  press("Start");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(once().body).toMatchObject({
    review_required: true,
    responsibility: "stock",
  });
  cleanSynth();
  await open({ who: NOVA, when: "repeats" });
  press("Details");
  await screen.findByLabelText("Responsibility");
  expect(screen.queryByRole("checkbox")).toBeNull();
});

test("leaving asks only when something was typed", async () => {
  const first = await open();
  press("Cancel");
  expect(first.cancel).toHaveBeenCalledTimes(1);
  cleanSynth();
  const second = await open();
  type(words(), "Count");
  press("Cancel");
  expect(await screen.findByRole("dialog")).toBeTruthy();
  expect(second.cancel).not.toHaveBeenCalled();
  press("Leave");
  expect(second.cancel).toHaveBeenCalledTimes(1);
});

test("what the assistant should do now goes to a chat and is not sent", async () => {
  await open();
  type(words(), " Count the shelves. ");
  press("start a chat");
  await waitFor(() =>
    expect(nav.push).toHaveBeenCalledWith("/workspace/chats/new"),
  );
  expect(Object.values(sessionStorage).join()).toContain(
    '"text":"Count the shelves."',
  );
  expect(server.sent).toHaveLength(0);
  cleanSynth();
  await open({ who: NOVA, when: "now" });
  expect(screen.queryByRole("button", { name: "start a chat" })).toBeNull();
});

test("opened from a conversation it answers there", async () => {
  const { given } = await open({
    who: null,
    when: "repeats",
    conversation: "chat-1",
  });
  expect(
    screen.getByRole("radio", { name: "The same conversation every time" }),
  ).toHaveProperty("checked", true);
  expect(box()).not.toContain("The answer is");
  type(words(), "Count the shelves.");
  press("Schedule");
  await waitFor(() => expect(given).toHaveBeenCalled());
  expect(once().body).toMatchObject({
    context_mode: "reuse_thread",
    thread_id: "chat-1",
  });
});

test("the form speaks Chinese", async () => {
  await open({ who: NOVA, when: "repeats" }, "zh-CN");
  expect(screen.getByRole("heading", { name: "新建任务" })).toBeTruthy();
  expect(box()).toMatch(
    /^每星期一 8:00 执行（.+）。首次：.+。每次的结果都会在“关注事项”中等你打开。$/,
  );
  pick("现在");
  expect(
    screen.getByText("Nova 会立即开始。由你审核结果，任务才算完成。"),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "开始" })).toBeTruthy();
});
