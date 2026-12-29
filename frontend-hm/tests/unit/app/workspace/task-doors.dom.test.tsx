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
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => null,
  usePersonNames: () => new Map(),
  PersonName: () => null,
}));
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
import { AssignmentCard } from "@/components/workspace/messages/assignment-card";
import { readAssignmentView } from "@/core/agent-instances/addresses";
import type { WorkRecord } from "@/core/agent-instances/api";
import { useSynthTasks } from "@/core/features/hooks";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { ownTask, synthTaskDetail } from "../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { json, NOVA, serve, server } from "../../helpers/task-server";

const WORK = "8".repeat(32);
const nova = synthDetail({ id: NOVA, name: "Nova", owner_id: "toni" });
const work = (overrides: Partial<WorkRecord> = {}): WorkRecord => ({
  ...workRecord(),
  id: WORK,
  instance_id: NOVA,
  creator_id: "toni",
  attempt: null,
  ...overrides,
});
const notStarted = {
  status: 409,
  detail: "x",
  reason: "storage-busy",
};

/** Draws its content again when the address changes, as the app does. */
function Addressed({ children }: { children: () => ReactNode }) {
  const [, draw] = useState(0);
  useLayoutEffect(() => {
    const pushState = window.history.pushState.bind(window.history);
    const replaceState = window.history.replaceState.bind(window.history);
    const then =
      (real: History["pushState"]): History["pushState"] =>
      (...args) => {
        real.apply(window.history, args);
        draw((count) => count + 1);
      };
    window.history.pushState = then(pushState);
    window.history.replaceState = then(replaceState);
    return () => {
      window.history.pushState = pushState;
      window.history.replaceState = replaceState;
    };
  }, []);
  return children();
}
const show = (address: string, content: () => ReactNode) => {
  window.history.replaceState(null, "", address);
  return act(async () => void renderSynth(<Addressed>{content}</Addressed>));
};
const page = (query: string) =>
  show(`/workspace/scheduled-tasks${query}`, () => <ScheduledTasksPage />);
const panel = (query: string, attention?: { href: string }) =>
  show(`/workspace/instances?instance=${NOVA}&tab=work${query}`, () => {
    const search = new URLSearchParams(location.search);
    return (
      <WorkPanel
        attention={attention}
        initialWork={search.get("work") ?? undefined}
        view={readAssignmentView(search)}
        instance={nova}
        policy={{ review_required: true }}
        canRead
        canActivate
        canStop
        canWrite
        lifecycleOperations={[]}
        lifecyclePending={false}
      />
    );
  });

const form = () => screen.findByTestId("task-form");
const words = () => screen.getByLabelText<HTMLTextAreaElement>(/^What should/);
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const chosen = () =>
  screen
    .getAllByRole<HTMLInputElement>("radio")
    .filter(({ checked }) => checked)
    .map(({ labels }) => labels?.[0]?.textContent);

beforeEach(() => serve(nav.fetch));
afterEach(() => {
  cleanSynth();
  rs.clearAllMocks();
});

test("the scheduled tasks open an empty form for the assistant", async () => {
  await page("?new=1");
  await form();
  expect(
    (await screen.findByLabelText<HTMLSelectElement>("Who does it?")).value,
  ).toBe("");
  expect(chosen()).toContain("Repeats");
});

test("one of the assistant's tasks is changed in the same form", async () => {
  server.own = [ownTask()];
  await page("?task=count&edit=1");
  await form();
  expect(
    screen.getByRole("heading", { level: 1, name: "Edit the task" }),
  ).toBeTruthy();
  expect(words().value).toBe("Count the shelves");
});

test("a copy of the assistant's task is a new one", async () => {
  server.own = [
    ownTask({
      status: "completed",
      title: "Shelves",
      own_name: true,
      done_when: "All of them.",
    }),
  ];
  await page("?task=count");
  fireEvent.click(
    (await screen.findAllByRole("button", { name: /^Make a copy/ }))[0]!,
  );
  await form();
  expect(
    screen.getByRole("heading", { level: 1, name: "New scheduled task" }),
  ).toBeTruthy();
  expect(words().value).toBe("Count the shelves");
  expect(screen.queryByLabelText("Name")).toBeNull();
});

test("a synth's task is changed at its address", async () => {
  server.timed = synthTaskDetail({ id: "timed-1" });
  await page("?task=timed-1&edit=1");
  await form();
  expect(screen.getByText("Nova · Shared")).toBeTruthy();
  expect(words().value).toBe("Count the shelves");
});

describe("a task that goes away while somebody types", () => {
  const SAID = /^This task can't be saved any more/;
  const doors: [string, () => Promise<void>, () => void][] = [
    [
      "the assistant's",
      () => {
        server.own = [ownTask()];
        return page("?task=count&edit=1");
      },
      () => (server.own = []),
    ],
    [
      "a synth's",
      () => {
        server.timed = synthTaskDetail({ id: "timed-1" });
        return page("?task=timed-1&edit=1");
      },
      () => (server.timed = null),
    ],
    [
      "one without a time",
      () => {
        server.work = work();
        return panel(`&work=${WORK}&assignment=edit`);
      },
      () => (server.work = null),
    ],
  ];
  /** As when the person comes back to the window. */
  const look = () =>
    act(async () => void window.dispatchEvent(new Event("visibilitychange")));

  test.each(doors)(
    "leaves the words there and says so: %s",
    async (_name, open, take) => {
      await open();
      await form();
      fireEvent.change(words(), { target: { value: "Count the boxes." } });
      take();
      await look();
      expect(await screen.findByText(SAID)).toBeTruthy();
      expect(words().value).toBe("Count the boxes.");
      press("Save");
      expect(document.activeElement?.textContent).toMatch(SAID);
      expect(server.sent).toHaveLength(0);
    },
  );

  test("names the synth when that is what the person lost", async () => {
    server.timed = synthTaskDetail({ id: "timed-1" });
    await page("?task=timed-1&edit=1");
    await form();
    server.timed = null;
    server.synths = [];
    await look();
    expect(await screen.findByText(SAID)).toBeTruthy();
    expect(
      await screen.findByText("Nova is not available to you any more."),
    ).toBeTruthy();
  });

  test("opened again, it is not there", async () => {
    server.timed = synthTaskDetail({ id: "timed-1" });
    await page("?task=timed-1&edit=1");
    await form();
    server.timed = null;
    await look();
    await screen.findByText(SAID);
    await act(async () =>
      window.history.replaceState(null, "", "/workspace/scheduled-tasks"),
    );
    await act(async () =>
      window.history.replaceState(
        null,
        "",
        "/workspace/scheduled-tasks?task=timed-1&edit=1",
      ),
    );
    expect(
      await screen.findByRole("button", { name: "Show all tasks" }),
    ).toBeTruthy();
    expect(screen.queryByTestId("task-form")).toBeNull();
  });
});

test("an address of nobody's task says that it is not there", async () => {
  await page("?task=nothing&edit=1");
  expect(
    await screen.findByRole("button", { name: "Show all tasks" }),
  ).toBeTruthy();
});

test("a new task at a synth is for it, and now", async () => {
  await panel("&assignment=new");
  await form();
  expect(
    (await screen.findByLabelText<HTMLSelectElement>("Who does it?")).value,
  ).toBe(NOVA);
  expect(chosen()).toContain("Now");
});

test("words typed at a synth are there again after a reload", async () => {
  await panel("&assignment=new");
  await form();
  fireEvent.change(words(), { target: { value: "Count the boxes." } });
  cleanSynth();
  await panel("&assignment=new");
  await form();
  expect(words().value).toBe("Count the boxes.");
});

test("a task that could not be started says why on its page", async () => {
  await panel("&assignment=new");
  await form();
  fireEvent.change(words(), { target: { value: "Count the boxes." } });
  server.work = work({ objective: "Count the boxes." });
  server.answers = [json({ work: server.work, refused: notStarted }, 201)];
  press("Start");
  const said = await screen.findByText(/^Nova's files are being changed/);
  expect(said).toBeTruthy();
  expect(location.search).toContain(`work=${WORK}`);
  expect(screen.getByRole("button", { name: "Work on this" })).toBeTruthy();
});

test("a task made from a suggestion says whose words it holds", async () => {
  server.work = work({
    suggestion: { id: "s", statement: "Count the crates" },
  });
  await panel(`&work=${WORK}`);
  fireEvent.click(
    await screen.findByRole("button", { name: "New task from this" }),
  );
  await form();
  server.answers = [json({ work: work(), refused: null }, 201)];
  press("Start");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body).toMatchObject({
    words_from: { work_id: WORK, suggestion: true, unaltered: ["words"] },
  });
});

test("a task without a time is changed in the same form", async () => {
  server.work = work();
  await panel(`&work=${WORK}&assignment=edit`);
  await form();
  expect(
    screen.getByRole("heading", { level: 1, name: "Edit the task" }),
  ).toBeTruthy();
  fireEvent.change(words(), { target: { value: "Count the boxes." } });
  server.answers = [json({ ...server.work, objective: "Count the boxes." })];
  press("Save");
  await waitFor(() => expect(server.sent).toHaveLength(1));
  expect(server.sent[0]!.body).toMatchObject({
    action: "edit",
    objective: "Count the boxes.",
  });
  expect(await screen.findByText(/saved/i)).toBeTruthy();
});

test.each<[string, Partial<WorkRecord>, RegExp, boolean]>([
  [
    "closed",
    { open_to_everyone: false, mine: "giver" },
    /^Nova · Only you · Given by/,
    true,
  ],
  [
    "somebody else's",
    { open_to_everyone: true, mine: null },
    /^Nova · Open to everyone · Given by/,
    false,
  ],
  ["of a private synth", { open_to_everyone: null }, /^Nova · Given by/, false],
  [
    "made at a set time",
    {
      open_to_everyone: true,
      mine: "giver",
      task: { id: "count", time: null },
    },
    /^Nova · Open to everyone · Given by/,
    false,
  ],
])(
  "a task without a time says who can open it: %s",
  async (_name, values, line, turns) => {
    server.work = work(values);
    // Elsewhere what was made at a set time is read on the page of its task.
    await panel(
      `&work=${WORK}`,
      values.task && { href: "/workspace/attention" },
    );
    expect((await screen.findByText(/Given by/)).textContent).toMatch(line);
    expect(screen.queryAllByRole("switch")).toHaveLength(turns ? 1 : 0);
    if (!turns) return;
    // It is the last thing about the task itself.
    const card = screen.getByRole("switch").closest("section")!;
    expect(card.lastElementChild!.contains(screen.getByRole("switch"))).toBe(
      true,
    );
    fireEvent.click(screen.getByRole("switch"));
    press("Open to everyone");
    await waitFor(() =>
      expect(server.sent).toEqual([
        {
          path: `/api/agent-instances/${NOVA}/work/${WORK}/open-to-everyone`,
          body: { open: true },
        },
      ]),
    );
  },
);

const FILE = "/mnt/spaces/home/conversations/thread/outputs/a.txt";
/** What the workspace around a conversation has asked for already. */
function Workspace({ children }: { children: ReactNode }) {
  return useSynthTasks() && children;
}
const card = () =>
  show("/workspace/chats/thread", () => (
    <Workspace>
      <AssignmentCard
        confirm
        threadId="thread"
        synth={nova}
        target={{ kind: "agent", id: NOVA, name: "Nova", access: "owner" }}
        draft={{
          objective: "Review the guide",
          success_criteria: "Report gaps",
          due_text: "Friday afternoon",
          due_at: null,
          files: [FILE],
        }}
      />
    </Workspace>
  ));
async function openCard() {
  await card();
  fireEvent.click(await screen.findByRole("button", { name: "Add task" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByTestId("task-form");
  return dialog;
}

test("a proposal in a conversation opens the form over it, filled in", async () => {
  const dialog = await openCard();
  // Who can open it is chosen in the form, so the card promises nothing about it.
  expect(document.body.textContent).not.toContain("is shared with will see");
  expect(
    screen.getByText(
      "Files of this conversation named here are copied to the task.",
    ),
  ).toBeTruthy();
  expect(document.activeElement).toBe(
    within(dialog).getByRole("heading", { level: 1 }),
  );
  expect(words().value).toBe("Review the guide. Deadline: Friday afternoon.");
  expect(chosen()).toContain("Now");
  expect(within(dialog).getByText("a.txt")).toBeTruthy();
  expect(within(dialog).getByDisplayValue("Report gaps")).toBeTruthy();
  server.answers = [json({ work: work(), refused: null }, 201)];
  press("Start");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(server.sent[0]!.body).toMatchObject({
    conversation_files: { thread_id: "thread", paths: ["outputs/a.txt"] },
    success_criteria: "Report gaps",
    words_from: { thread_id: "thread", unaltered: ["words", "done"] },
  });
  expect(screen.queryByRole("button", { name: "Add task" })).toBeNull();
  expect(screen.getByRole("link").getAttribute("href")).toContain(WORK);
  expect(nav.push).not.toHaveBeenCalled();
});

test("a proposal that could not be started opens its page", async () => {
  await openCard();
  server.answers = [json({ work: work(), refused: notStarted }, 201)];
  press("Start");
  await waitFor(() =>
    expect(nav.push).toHaveBeenCalledWith(expect.stringContaining(WORK)),
  );
});

test("the window over a conversation closes without a question when nothing was typed", async () => {
  const dialog = await openCard();
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("button", { name: "Add task" })).toBeTruthy();
});
