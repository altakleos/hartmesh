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

const nav = rs.hoisted(() => ({ fetch: rs.fn(), user: "toni", inactive: "" }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn() }),
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: nav.user,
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
  /** The mark is left out where the sentence itself says it. */
  class Names extends Map<string, string> {
    override get(id: string, position?: "bare") {
      const name = super.get(id);
      return name && nav.inactive === id && position !== "bare"
        ? `${name} (no longer active)`
        : name;
    }
  }
  const people = new Names([
    ["casey", "Casey Hall"],
    ["bo", "Bo Lind"],
    ["toni", "Toni Reed"],
  ]);
  return {
    usePersonName: (id: string) =>
      id === nav.user ? "you" : (people.get(id) ?? null),
    usePersonNames: () => people,
    PersonName: () => null,
  };
});
rs.mock("@/components/workspace/instances/area-files", () => ({
  AreaFiles: () => null,
}));

import { WorkPanel } from "@/components/workspace/instances/work-panel";
import type { WorkRecord } from "@/core/agent-instances/api";
import type { InputRequest, InputResponse } from "@/core/attention/api";

import { workRecord } from "../../../fixtures/agent-work";
import { inputRequest } from "../../../fixtures/attention";
import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { json, NOVA, serve, server } from "../../helpers/task-server";

const WORK = "8".repeat(32);
const ASKED = "4".repeat(32);

beforeEach(() => {
  serve(nav.fetch);
  nav.user = "toni";
  nav.inactive = "";
});
afterEach(cleanSynth);

/** Toni gave it to Nova, which is Casey's, and it asks something. */
function asks(
  task: Partial<WorkRecord> = {},
  question: Partial<InputRequest> = {},
) {
  server.work = {
    ...workRecord(),
    id: WORK,
    instance_id: NOVA,
    creator_id: "toni",
    giver_id: "toni",
    status: "blocked",
    attempt: null,
    human_input_request_id: ASKED,
    open_to_everyone: false,
    mine: "giver",
    ...task,
  };
  server.question = inputRequest({
    id: ASKED,
    instance_id: NOVA,
    work_id: WORK,
    question: "Which shelves?",
    read_revision: 1,
    ...question,
  });
}
async function show(locale?: "zh-CN" | "en-US", view = "") {
  const synth = synthDetail({
    id: NOVA,
    name: "Nova",
    owner_id: "casey",
    access: nav.user === "casey" ? "owner" : "shared",
  });
  server.synths = [synth];
  let shown!: ReturnType<typeof renderSynth>;
  await act(
    async () =>
      void (shown = renderSynth(
        <WorkPanel
          instance={synth}
          canRead
          canWrite
          canActivate
          canStop
          lifecyclePending={false}
          initialWork={WORK}
          view={view as "edit"}
        />,
        locale,
      )),
  );
  if (!view) await screen.findByText("Which shelves?");
  return shown;
}
const card = () => screen.getByText("Which shelves?").closest("section")!;
const button = (name: string) => screen.queryByRole("button", { name });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const sent = () => server.sent.filter(({ path }) => !path.endsWith("/read"));
const colleague = (question: Partial<InputRequest> = {}) => {
  nav.user = "bo";
  asks({ open_to_everyone: true, mine: null }, question);
};
const reply = (actor_id: string): InputResponse => ({
  id: "reply",
  actor_id,
  request_revision: 1,
  disposition: "supplied",
  text: "The upper ones",
  sources: [],
  created_at: "2026-12-14T08:20:00Z",
});

test("whoever gave a task answers it and has it in hand on somebody else's synth", async () => {
  asks({}, { can_answer: false });
  await show();
  await within(card()).findByRole("button", { name: "Save and resume" });
  for (const name of ["Save only", "I can’t answer", "Edit…", "Withdraw…"])
    expect(button(name)).toBeTruthy();
  expect(document.body.textContent).not.toContain("can answer.");
  // Nobody else can open it, so nothing says that others read along.
  expect(screen.queryByText(/^Everyone/)).toBeNull();
  press("I can’t answer");
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("This is saved with the question.");
  expect(dialog.textContent).not.toContain("everyone");
});

test("whoever gave a task changes it on somebody else's synth, and its owner does not", async () => {
  asks({ open_to_everyone: true });
  await show(undefined, "edit");
  expect(
    await screen.findByRole("heading", { level: 1, name: "Edit the task" }),
  ).toBeTruthy();
  cleanSynth();
  nav.user = "casey";
  asks({ open_to_everyone: true, mine: null });
  await show(undefined, "edit");
  expect(await screen.findByText("Which shelves?")).toBeTruthy();
  expect(
    screen.queryByRole("heading", { level: 1, name: "Edit the task" }),
  ).toBeNull();
});

test("only an open question is closed by editing, a result to review is none", async () => {
  const closes = /^Saving closes the open question\./;
  asks();
  await show(undefined, "edit");
  expect(await screen.findByText(closes)).toBeTruthy();
  cleanSynth();
  asks({ status: "submitted", review_state: "pending" }, { purpose: "review" });
  await show(undefined, "edit");
  await screen.findByRole("heading", { level: 1, name: "Edit the task" });
  expect(screen.queryByText(closes)).toBeNull();
});

test("the giver and the synth's owner stop what works on an open task, a colleague does not", async () => {
  for (const user of ["toni", "casey", "bo"]) {
    nav.user = user;
    asks({
      open_to_everyone: true,
      mine: user === "toni" ? "giver" : null,
      status: "open",
      human_input_request_id: null,
      attempt: { ...workRecord().attempt!, requester_id: "toni" },
    });
    await show(undefined, "detail");
    await screen.findByText(/^Nova is working on this/);
    expect([user, !!button("Stop")]).toEqual([user, user !== "bo"]);
    cleanSynth();
  }
});

test("a decision is the giver's, too", async () => {
  asks({}, { purpose: "decision", choices: ["Upper", "Lower"] });
  await show();
  await within(card()).findByRole("button", { name: "Decide and resume" });
  expect(button("Decide only")).toBeTruthy();
  expect(screen.getAllByText("Upper")).toHaveLength(1);
});

test("a result that waits for the giver is the giver's to accept", async () => {
  asks(
    {
      status: "submitted",
      review_state: "pending",
      human_input_request_id: null,
      outcome: {
        id: "e".repeat(32),
        statement: "Which shelves?",
        evidence_revision: 1,
        sources: [],
      },
    },
    {},
  );
  await show();
  expect(
    await screen.findByRole("button", { name: "Request changes" }),
  ).toBeTruthy();
  expect(document.querySelector("article")!.textContent).not.toContain(
    "to review",
  );
  expect(button("Ask everyone")).toBeNull();
});

test("the synth's owner reads an open task of somebody else and only answers", async () => {
  nav.user = "casey";
  asks({ open_to_everyone: true, mine: null });
  await show();
  await within(card()).findByRole("button", { name: "Save and resume" });
  for (const name of [
    "Save only",
    "I can’t answer",
    "Ask everyone",
    "Edit…",
    "Withdraw…",
  ])
    expect(button(name)).toBeNull();
});

describe("the synth's owner, once whoever gave it has left,", () => {
  const LEFT = /^Waiting for you\. .*so it has come to you\.$/;
  test.each([
    [
      "account-off",
      "en-US",
      "Waiting for you. Toni Reed gave this task. Their account is turned off, so it has come to you.",
    ],
    [
      "account-deleted",
      "en-US",
      "Waiting for you. The person who gave this task has left, so it has come to you.",
    ],
    [
      "account-off",
      "zh-CN",
      "等待你处理。此任务由 Toni Reed 交办。对方的账号已停用，因此转给了你。",
    ],
    [
      "account-deleted",
      "zh-CN",
      "等待你处理。交办此任务的人已离开，因此转给了你。",
    ],
  ] as const)(
    "reads at its question why (%s, %s)",
    async (mine, locale, told) => {
      nav.user = "casey";
      nav.inactive = "toni";
      asks({ mine, holder_id: "casey" });
      await show(locale);
      // Beneath the title it is still told of the name.
      expect(
        screen.getAllByText(/^Nova · .*Toni Reed \(no longer active\)/),
      ).toHaveLength(1);
      const line = await within(card()).findByText(told);
      expect(
        line.compareDocumentPosition(within(card()).getByRole("textbox")),
      ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
      expect(screen.getAllByText(told)).toHaveLength(1);
    },
  );

  test("reads it at a result to review, and where the work stands still", async () => {
    nav.user = "casey";
    nav.inactive = "toni";
    const mine = "account-off" as const;
    for (const how of [
      {
        status: "submitted" as const,
        review_state: "pending" as const,
        outcome: {
          id: "e".repeat(32),
          statement: "All counted.",
          evidence_revision: 1,
          sources: [],
        },
      },
      { status: "open" as const },
    ]) {
      asks({ mine, human_input_request_id: null, ...how });
      await show(undefined, "detail");
      const [line, ...more] = await screen.findAllByText(LEFT);
      expect(line!.textContent).toContain("Toni Reed gave this task.");
      expect(more).toEqual([]);
      cleanSynth();
    }
  });

  test("does not read it while the synth works, when it is over, or of an own task", async () => {
    nav.user = "casey";
    const mine = "account-off" as const;
    for (const how of [
      {
        mine,
        status: "open" as const,
        attempt: { ...workRecord().attempt!, status: "running" as const },
      },
      { mine, status: "cancelled" as const },
      { mine: "giver" as const, status: "open" as const },
    ]) {
      asks({
        objective: "Count the shelves",
        human_input_request_id: null,
        ...how,
      });
      await show(undefined, "detail");
      await screen.findByRole("heading", { name: "Count the shelves" });
      expect(screen.queryByText(LEFT)).toBeNull();
      cleanSynth();
    }
  });
});

test("a colleague is told for whom it is, and answers", async () => {
  colleague();
  await show();
  expect(
    await within(card()).findByText(
      "Nova is working on this for Toni Reed, and asks everyone who can use it. The first answer is enough.",
    ),
  ).toBeTruthy();
  expect(button("Save only")).toBeNull();
  expect(button("I can’t answer")).toBeNull();
  expect(document.body.textContent).not.toContain("Only Casey");
  fireEvent.change(within(card()).getByRole("textbox"), {
    target: { value: "The upper ones" },
  });
  const answered = { ...server.question!, state: "answered" as const };
  server.answers = [json({ ...answered, started: true })];
  server.question = answered;
  server.replies = [reply("bo")];
  press("Save and resume");
  await screen.findByText(/^Your answer is saved\./);
  // The server lets the work go on, so nothing else is sent.
  expect(sent().map(({ path }) => path.split("/").at(-1))).toEqual([
    "responses",
  ]);
  expect(document.body.textContent).not.toContain("resume it");
});

test("whose answer could not start the work reads who can resume it", async () => {
  for (const [waits_for, told] of [
    ["toni", "Only Toni Reed can resume it."],
    [null, "Nobody can resume it at the moment."],
  ] as const) {
    colleague();
    await show();
    fireEvent.change(await within(card()).findByRole("textbox"), {
      target: { value: "The upper ones" },
    });
    const answered = { ...server.question!, state: "answered" as const };
    server.answers = [json({ ...answered, started: false, waits_for })];
    server.question = answered;
    server.replies = [reply("bo")];
    press("Save and resume");
    expect(
      await screen.findByText(
        `Your answer is saved. Nova has not picked this up yet. ${told}`,
      ),
    ).toBeTruthy();
    expect(button("Resume")).toBeNull();
    cleanSynth();
  }
});

test("a colleague decides on an open task, too", async () => {
  colleague({ purpose: "decision", choices: ["Upper", "Lower"] });
  await show();
  await within(card()).findByRole("button", { name: "Decide and resume" });
  expect(button("Decide only")).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: "Upper" }));
  server.answers = [json({ ...server.work, started: true })];
  press("Decide and resume");
  await waitFor(() => expect(sent()).toHaveLength(1));
  await waitFor(() =>
    expect(document.querySelector("[aria-busy=true]")).toBeNull(),
  );
  expect(sent().map(({ path }) => path.split("/").at(-1))).toEqual([
    "commands",
  ]);
});

test("a task that was closed meanwhile is gone for a colleague who answers", async () => {
  colleague();
  await show();
  fireEvent.change(await within(card()).findByRole("textbox"), {
    target: { value: "The upper ones" },
  });
  server.answers = [json({ detail: "x" }, 404)];
  server.work = null;
  press("Save and resume");
  await waitFor(() => expect(screen.queryByText("Which shelves?")).toBeNull());
});

test("once it was answered, only the giver can resume", async () => {
  for (const mine of ["giver", null] as const) {
    nav.user = mine ? "toni" : "bo";
    asks({ open_to_everyone: true, mine }, { state: "answered" });
    server.replies = [reply("casey")];
    await show();
    await screen.findByText(/^Casey Hall answered\. Nova/);
    expect(!!button("Resume")).toBe(!!mine);
    cleanSynth();
  }
});

test("somebody who is slower is told who was faster", async () => {
  for (const [answered_by, told] of [
    ["casey", "Casey Hall has already answered this."],
    [null, "Somebody else has already answered this."],
  ] as const) {
    colleague();
    await show();
    fireEvent.change(await within(card()).findByRole("textbox"), {
      target: { value: "The lower ones" },
    });
    server.answers = [
      json({ detail: "x", reason: "already-answered", answered_by }, 409),
    ];
    // The work went on, and asks nothing any more.
    server.work = {
      ...server.work!,
      status: "open",
      human_input_request_id: null,
    };
    press("Save and resume");
    await waitFor(() =>
      expect(
        screen.getAllByRole("alert").map(({ textContent }) => textContent),
      ).toContain(told),
    );
    cleanSynth();
  }
});

test("a refused answer is not told at the next question", async () => {
  asks();
  await show();
  server.answers = [json({ detail: "x", reason: "unknown" }, 422)];
  fireEvent.change(await screen.findByRole("textbox"), {
    target: { value: "The upper ones" },
  });
  press("Save and resume");
  const refused = "That did not work. Refresh the page, then try again.";
  await screen.findByText(refused);
  const next = "7".repeat(32);
  server.work = { ...server.work!, human_input_request_id: next, revision: 9 };
  server.question = {
    ...server.question!,
    id: next,
    question: "Which wall?",
  };
  await waitFor(() => expect(screen.getByText("Which wall?")).toBeTruthy(), {
    timeout: 8000,
  });
  await waitFor(() => expect(screen.queryByText(refused)).toBeNull());
});

test("an answer from elsewhere is told while one is typed", async () => {
  colleague();
  await show();
  fireEvent.change(await within(card()).findByRole("textbox"), {
    target: { value: "The lower ones" },
  });
  server.answers = [json({ detail: "x" }, 409)];
  server.question = { ...server.question!, state: "answered" };
  server.replies = [reply("casey")];
  press("Save and resume");
  await waitFor(() =>
    expect(
      screen.getAllByRole("alert").map(({ textContent }) => textContent),
    ).toContain("Casey Hall has already answered this."),
  );
});

test("everyone is asked only after the giver agreed, and what was typed stays", async () => {
  server.people = [
    { id: "bo", name: "Bo Lind", email: "bo@example.com", active: true },
  ];
  asks();
  await show();
  const field = await within(card()).findByRole<HTMLTextAreaElement>("textbox");
  fireEvent.change(field, { target: { value: "The upper ones" } });
  press("Ask everyone");
  const dialog = await screen.findByRole("dialog", { name: "Ask everyone?" });
  expect(
    await within(dialog).findByText(
      "Everyone who can use Nova, now or later, can then open this whole task, with its results and files, and is asked this question. Today that is Bo Lind.",
    ),
  ).toBeTruthy();
  expect(sent()).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Ask everyone" }));
  const line = await within(card()).findByText(
    "Everyone who can use Nova is asked. The first answer is enough.",
  );
  expect(sent()).toEqual([
    {
      path: `/api/agent-instances/${NOVA}/work/${WORK}/open-to-everyone`,
      body: { open: true },
    },
  ]);
  await waitFor(() => expect(button("Ask everyone")).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(line));
  expect(within(card()).getByRole<HTMLTextAreaElement>("textbox").value).toBe(
    "The upper ones",
  );
});

test("a result waits for whoever took the giver's place", async () => {
  for (const [holder_id, told] of [
    ["casey", "Waiting for Casey Hall to review."],
    [null, "Waiting for Toni Reed to review."],
  ] as const) {
    nav.user = "bo";
    asks({
      open_to_everyone: true,
      mine: null,
      holder_id,
      status: "submitted",
      review_state: "pending",
      human_input_request_id: null,
      outcome: {
        id: "e".repeat(32),
        statement: "Forty shelves.",
        evidence_revision: 1,
        sources: [],
      },
    });
    await show(undefined, "detail");
    expect(await screen.findByText(told)).toBeTruthy();
    cleanSynth();
  }
});

test("an older question without a request is not promised to everyone", async () => {
  for (const [user, answers] of [
    ["toni", true],
    ["casey", true],
    ["bo", false],
  ] as const)
    for (const open of [true, false]) {
      nav.user = user;
      if (!open && user !== "toni") continue;
      asks({
        open_to_everyone: open,
        mine: user === "toni" ? "giver" : null,
        human_input_request_id: null,
        blocker: {
          id: "f".repeat(32),
          kind: "information",
          question: "Which shelves?",
          revision: 1,
        },
      });
      await show();
      await within(card()).findByText(
        answers ? "Your answer" : "Waiting for Toni Reed",
      );
      expect([user, !!button("Save and resume")]).toEqual([user, answers]);
      expect(button("Ask everyone")).toBeNull();
      expect(document.body.textContent).not.toContain("first answer");
      cleanSynth();
    }
});

test("work made at a set time is opened with its task", async () => {
  asks({ task: { id: "count", time: null } });
  const synth = synthDetail({ id: NOVA, name: "Nova", owner_id: "toni" });
  await act(
    async () =>
      void renderSynth(
        <WorkPanel
          instance={synth}
          attention={{ href: "/workspace/attention" }}
          canRead
          canWrite
          canActivate
          lifecyclePending={false}
          initialWork={WORK}
          view={null}
        />,
      ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Ask everyone" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Ask everyone" }));
  await waitFor(() =>
    expect(sent()).toEqual([
      { path: "/api/synth-tasks/count/open-to-everyone", body: { open: true } },
    ]),
  );
  await screen.findByText(/^Everyone who can use Nova is asked/);
});

test.each([
  ["refused", () => json({ detail: "x", reason: "private-synth" }, 409)],
  ["broken", () => json({ detail: "x" }, 500)],
  ["lost", () => new Error("lost")],
])(
  "asking everyone that failed is told, and can be tried again: %s",
  async (_, answer) => {
    asks();
    await show();
    await screen.findByRole("button", { name: "Ask everyone" });
    server.answers = [answer()];
    press("Ask everyone");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Ask everyone" }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(
      "That did not work. Refresh the page, then try again.",
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(button("Ask everyone")),
    );
    expect(
      screen.queryByText(/^Everyone who can use Nova is asked/),
    ).toBeNull();
  },
);

test("closing whose answer was lost, and was stored, is never told as failed", async () => {
  asks({ open_to_everyone: true });
  const view = await show();
  const control = await screen.findByRole("switch");
  server.answers = [new Error("lost")];
  const failed = /^That did not work/;
  // The server stored it.
  server.work = { ...server.work!, open_to_everyone: false };
  // It is read again before the last of the other readings is there.
  let go = () => undefined as void;
  const last = new Promise<void>((done) => (go = done));
  const answers = nav.fetch.getMockImplementation()!;
  nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.includes(`/work/${WORK}/history`)) await last;
    return answers(url, init) as Promise<Response>;
  });
  await act(async () => void fireEvent.click(control));
  await waitFor(() =>
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe(
      "false",
    ),
  );
  await act(async () => go());
  await waitFor(() => expect(control.closest("[aria-busy=true]")).toBeNull());
  expect(sent().map(({ path }) => path)).toEqual([
    `/api/agent-instances/${NOVA}/work/${WORK}/open-to-everyone`,
  ]);
  expect(server.answers).toEqual([]);
  expect(screen.queryByText(failed)).toBeNull();
  server.work = { ...server.work, open_to_everyone: true };
  await act(async () => void (await view.client.refetchQueries()));
  await waitFor(() =>
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe(
      "true",
    ),
  );
  expect(screen.queryByText(failed)).toBeNull();
});

test("where it is not known whether everyone is asked, the focus is on what is told", async () => {
  asks();
  await show();
  await screen.findByRole("button", { name: "Ask everyone" });
  server.answers = [new Error("lost")];
  press("Ask everyone");
  const dialog = await screen.findByRole("dialog");
  const answers = nav.fetch.getMockImplementation()!;
  nav.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith(`/work/${WORK}`)) throw new Error("lost");
    return answers(url, init) as Promise<Response>;
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Ask everyone" }));
  await screen.findByText(
    "That did not work. Refresh the page, then try again.",
  );
  expect(button("Ask everyone")).toBeNull();
  await waitFor(() =>
    expect(document.activeElement?.getAttribute("role")).toBe("alert"),
  );
});

test("the task of a private synth has nobody to ask", async () => {
  asks({ open_to_everyone: null });
  await show();
  await within(card()).findByRole("button", { name: "Save and resume" });
  expect(button("Ask everyone")).toBeNull();
  expect(screen.queryByText(/Everyone/)).toBeNull();
});

test("without the switch it is as before", async () => {
  asks({ open_to_everyone: undefined, mine: undefined });
  await show();
  expect(
    await screen.findByText(
      "Everyone Nova is shared with can read questions and answers.",
    ),
  ).toBeTruthy();
  expect(screen.getByText("Only Casey Hall can answer.")).toBeTruthy();
  expect(button("Save and resume")).toBeNull();
  expect(button("Ask everyone")).toBeNull();
});

test("in Chinese", async () => {
  asks();
  await show("zh-CN");
  fireEvent.click(await screen.findByRole("button", { name: "询问所有人" }));
  const dialog = await screen.findByRole("dialog", { name: "询问所有人？" });
  expect(dialog.textContent).toContain(
    "此后，所有能使用 Nova 的人，无论现在还是以后，都能打开整个任务，包括结果和文件，并会收到这个问题。",
  );
  fireEvent.click(within(dialog).getByRole("button", { name: "询问所有人" }));
  expect(
    await screen.findByText("已询问所有能使用 Nova 的人。有一人回答即可。"),
  ).toBeTruthy();
});
