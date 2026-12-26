import { expect, test, type Page } from "@playwright/test";

import type { WorkRecord } from "../../src/core/agent-instances/api";
import type { InputRequest } from "../../src/core/attention/api";
import type { SynthTaskDetail, TaskTime } from "../../src/core/synth-tasks/api";
import { workRecord } from "../fixtures/agent-work";
import { inputRequest } from "../fixtures/attention";
import { synthDetail } from "../fixtures/synth";
import { ownTask, synthTaskDetail, taskTime } from "../fixtures/synth-tasks";

import { mockLangGraphAPI } from "./utils/mock-api";

const NOVA = "a".repeat(32);
const PIECE = "c".repeat(32);
const QUESTION = "f".repeat(32);
const LIST = "/workspace/scheduled-tasks";
const TAB = `/workspace/instances?instance=${NOVA}&tab=work`;
// Pictures for looking at, only when somebody asks for them.
const PICTURES = process.env.TASK_FORM_PICTURES;
const zone = "America/Denver";
const at = (day: number) => `2026-12-${day}T15:00:00Z`;
const last = (state: string, rest: Partial<TaskTime> = {}) => ({
  state,
  last: taskTime({ at: at(24), state, ...rest }),
});

const piece = (overrides: Partial<WorkRecord> = {}): WorkRecord => ({
  ...workRecord(),
  id: PIECE,
  instance_id: NOVA,
  creator_id: "default",
  objective: "Count the shelves",
  review_required: false,
  status: "completed",
  review_state: "reported",
  outcome: {
    id: "e".repeat(32),
    statement:
      "All 40 shelves are counted. Two of them hold less than last week.\n\nThe list has every shelf with its number.",
    evidence_revision: 1,
    sources: [
      {
        kind: "space_file",
        space_id: "9".repeat(32),
        path: "library/shelves.csv",
        before_upgrade: false,
      } as unknown as WorkRecord["sources"][number],
    ],
  },
  attempt: {
    ...workRecord().attempt!,
    status: "succeeded",
    started_at: at(24),
  },
  ...overrides,
});
const unfinished = piece({
  status: "open",
  review_state: "none",
  outcome: null,
  attempt: { ...piece().attempt!, status: "failed" },
});
const asks = piece({
  status: "open",
  review_state: "none",
  outcome: null,
  human_input_request_id: QUESTION,
  attempt: { ...piece().attempt!, started_at: at(23) },
});

const STATES: Record<
  string,
  { task: Partial<SynthTaskDetail>; work?: WorkRecord; paused?: boolean }
> = {
  done: { task: last("result") },
  question: { task: last("question"), work: asks },
  skipped: {
    task: { ...last("skipped"), state: "question" },
    work: asks,
  },
  failed: { task: last("error"), work: unfinished },
  long: { task: last("time_limit", { limit_seconds: 900 }), work: unfinished },
  paused: { task: last("result"), paused: true },
  off: {
    task: {
      ...last("result"),
      status: "paused",
      given_by: "casey",
      off: { reason: "new_owner", at: at(24), previous_owner: "casey" },
      acts: ["change", "withdraw", "resume"],
    },
  },
};

const OLDER = "8".repeat(32);
/** What it was given at the time before; the server names the task and that time. */
const older = piece({
  id: OLDER,
  task: { id: "count", time: "time-17" },
  outcome: {
    ...piece().outcome!,
    id: "7".repeat(32),
    statement:
      "All 38 shelves are counted. None of them holds less than last week.",
  },
  attempt: {
    ...piece().attempt!,
    started_at: at(17),
    conversation_readable: true,
    thread_id: "chat-17",
  },
});
const none = { result: null, work_id: null };
/** Its times before, one of each kind. */
const EARLIER: TaskTime[] = [
  taskTime({
    id: "time-17",
    at: at(17),
    result: older.outcome!.statement,
    work_id: OLDER,
  }),
  taskTime({
    id: "time-15",
    at: at(15),
    state: "error",
    pressed_by: "casey",
    work_id: OLDER,
  }),
  taskTime({
    id: "time-14",
    at: at(14),
    state: "skipped",
    ...none,
    skipped: {
      reason: "question",
      count: 3,
      first_at: at(12),
      last_at: at(14),
      work_id: OLDER,
      held_at: at(10),
    },
  }),
];

interface Server {
  task: SynthTaskDetail;
  earlier: TaskTime[];
  work: WorkRecord;
  sent: { path: string; body: Record<string, unknown> }[];
  /** What comes back for the next acts; null is a lost answer. */
  answers: (null | { status: number; json: unknown })[];
}

async function serve(
  page: Page,
  state: keyof typeof STATES,
  { zh = false, mine = true } = {},
): Promise<Server> {
  mockLangGraphAPI(page);
  await page.clock.setFixedTime(new Date("2026-12-24T18:00:00Z"));
  const owner = mine ? "default" : "casey";
  const { task, work = piece(), paused } = STATES[state]!;
  const status = paused ? "suspended" : "active";
  const server: Server = {
    work,
    earlier: EARLIER,
    sent: [],
    answers: [],
    task: synthTaskDetail({
      id: "count",
      name: "Count the shelves in the back room",
      objective:
        "Count the shelves in the back room and compare them with last week.",
      success_criteria: "Every shelf has a number.",
      synth: { id: NOVA, name: "Nova", status, owner_id: owner },
      shared: true,
      open_to_everyone: !mine,
      mine: mine ? "giver" : null,
      given_by: owner,
      timezone: zone,
      next_run_at: at(28),
      work_id: PIECE,
      acts: mine ? ["change", "withdraw", "pause", "run"] : [],
      ...task,
    }),
  };
  // The work goes with its task: whose it is, and who else can open it.
  const its = () => ({
    ...server.work,
    task: { id: "count", time: null },
    giver_id: owner,
    mine: server.task.mine,
    open_to_everyone: server.task.open_to_everyone,
  });
  const question = (): InputRequest => {
    const can = mine || !!server.task.open_to_everyone;
    return inputRequest({
      id: QUESTION,
      instance_id: NOVA,
      work_id: PIECE,
      question: "The third shelf is empty. Should it be counted, too?",
      reason: "Last week it was counted.",
      expected_response: "Yes or no.",
      can_answer: can,
      can_decide: can,
    });
  };
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
        },
        storage_spaces: { enabled: true },
        scheduled_tasks: { max_active_tasks_per_user: 20 },
        synth_tasks: true,
      },
    }),
  );
  await page.route("**/api/v1/auth/users**", (route) =>
    route.fulfill({
      json: {
        users: [
          {
            id: "casey",
            name: "Casey Hall",
            email: "casey@example.com",
            active: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/tasks/scheduled", (route) =>
    route.fulfill({
      json: {
        tasks: [
          {
            ...ownTask({
              id: "own-1",
              title: "Summary of the open repairs",
              timezone: zone,
              next_run_at: at(25),
            }),
            synth: null,
            shared: false,
          },
          ...(mine ? [server.task] : []),
        ],
      },
    }),
  );
  await page.route("**/api/synth-tasks/**", (route) => {
    const request = route.request();
    const { pathname, searchParams } = new URL(request.url());
    if (pathname.endsWith("/earlier")) {
      const only = searchParams.get("time");
      return route.fulfill({
        json: {
          times: server.earlier.filter(({ id }) => !only || id === only),
          next_cursor: null,
        },
      });
    }
    if (request.method() === "GET") return route.fulfill({ json: server.task });
    if (pathname.endsWith("/opened"))
      return route.fulfill({ json: { id: "count", waits: false } });
    const body = request.postDataJSON() as Record<string, unknown>;
    server.sent.push({ path: pathname, body });
    const answer = server.answers.shift();
    if (answer === null) return route.abort();
    if (!answer && pathname.endsWith("/open-to-everyone"))
      server.task = { ...server.task, open_to_everyone: !!body.open };
    return route.fulfill(answer ?? { json: server.task });
  });
  await page.route("**/api/human-input/**", (route) =>
    route.fulfill({
      json: route.request().url().includes("/responses")
        ? { responses: [], has_more: false }
        : question(),
    }),
  );
  const nova = synthDetail({
    id: NOVA,
    name: "Nova",
    owner_id: owner,
    status,
    access: mine ? "owner" : "shared",
  });
  await page.route("**/api/agent-instances**", (route) => {
    const { pathname: path } = new URL(route.request().url());
    if (path.endsWith("/tasks"))
      return route.fulfill({
        json: { work: [], total: 0, next_cursor: null, tasks: [server.task] },
      });
    if (path.endsWith("/agent-instances"))
      return route.fulfill({ json: { instances: [nova] } });
    if (path.endsWith("/notices"))
      return route.fulfill({ json: { new_for_me: 0, ownerless: null } });
    if (path.endsWith("/lifecycle"))
      return route.fulfill({ json: { operations: [] } });
    if (path.endsWith("/history"))
      return route.fulfill({
        json: {
          events: [
            {
              id: "1",
              revision: 5,
              action: "attempt_settled",
              actor_id: "default",
              created_at: at(24),
              record: its(),
              report: { attempt_id: server.work.attempt!.id },
            },
          ],
          has_more: false,
        },
      });
    if (path.endsWith(NOVA)) return route.fulfill({ json: nova });
    if (path.endsWith(`/work/${PIECE}`)) return route.fulfill({ json: its() });
    if (path.endsWith(`/work/${OLDER}`)) return route.fulfill({ json: older });
    if (path.endsWith("/sharing"))
      return route.fulfill({
        json: { owner_id: owner, people: [{ user_id: "casey" }] },
      });
    if (path.endsWith("/files"))
      return route.fulfill({ json: { entries: [], files: [] } });
    return route.fulfill({ status: 404, json: {} });
  });
  if (zh)
    await page.addInitScript(() => {
      document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    });
  return server;
}
const heading = (page: Page) =>
  page.getByTestId("synth-task-page").getByRole("heading").first();
async function open(page: Page, from = false) {
  await page.goto(`${LIST}?task=count${from ? `&from=${NOVA}` : ""}`);
  await expect(heading(page)).toHaveText("Count the shelves in the back room", {
    timeout: 30_000,
  });
}

const wide = (page: Page) =>
  page.evaluate(
    () =>
      document.documentElement.scrollWidth -
      document.documentElement.clientWidth,
  );

/** What is cut off at the side, where a scroll bar would not show it. */
const sticksOut = (page: Page, id: string) =>
  page.getByTestId(id).evaluate((root) =>
    [...root.querySelectorAll("p, h2, h3, h4, button, a")]
      .filter((element) => {
        const { width, right } = element.getBoundingClientRect();
        return width > 1 && right > window.innerWidth + 1;
      })
      .map((element) => element.textContent),
  );

/** The one without a synth, which ran twice. */
async function openOwn(page: Page) {
  const run = (day: number, summary: string) => ({
    id: `run-${day}`,
    task_id: "own-1",
    thread_id: `chat-${day}`,
    run_id: `run-${day}`,
    summary,
    scheduled_for: at(day),
    trigger: "scheduled",
    status: "success",
    error: null,
    attempt_count: 1,
    started_at: at(day),
    finished_at: at(day),
    created_at: at(day),
  });
  await page.route("**/api/scheduled-tasks/own-1/runs?*", (route) =>
    route.fulfill({
      json: [
        run(24, "Nine repairs are open. Two wait for a part."),
        run(23, "Six repairs are open. None waits for a part."),
      ],
    }),
  );
  await page.goto(`${LIST}?task=own-1`);
  await expect(page.getByText("Nine repairs are open.").first()).toBeVisible({
    timeout: 30_000,
  });
}

for (const zh of [false, true])
  test(`@phone the page of one without a synth fits, too, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await serve(page, "done", { zh });
    await openOwn(page);
    const target = await page
      .getByRole("link", {
        name: zh ? "打开对话" : "Open the conversation",
        exact: true,
      })
      .boundingBox();
    expect(target!.height).toBeGreaterThanOrEqual(isMobile ? 43.5 : 35.5);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    for (const width of isMobile ? [320, 360] : [768, 1024, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => wide(page)).toBeLessThanOrEqual(0);
      expect(await sticksOut(page, "scheduled-task-detail")).toEqual([]);
    }
  });

for (const zh of [false, true])
  test(`@phone the page fits in every state, with large text, too, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    for (const state of ["question", "failed", "off"]) {
      await serve(page, state, { zh });
      await page.setViewportSize({ width: isMobile ? 320 : 1280, height: 800 });
      await open(page);
      expect(await wide(page)).toBeLessThanOrEqual(0);
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      for (const width of isMobile ? [320, 360] : [768, 1024, 1280]) {
        await page.setViewportSize({ width, height: 800 });
        await expect.poll(() => wide(page)).toBeLessThanOrEqual(0);
        expect(await sticksOut(page, "synth-task-page")).toEqual([]);
      }
      await page.unrouteAll({ behavior: "ignoreErrors" });
    }
  });

test("on a tablet both kinds stand in one column with small buttons", async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 1024 });
  for (const [id, show] of [
    ["synth-task-page", open],
    ["scheduled-task-detail", openOwn],
  ] as const) {
    await serve(page, "done");
    await show(page);
    const { x, width } = (await page.getByTestId(id).boundingBox())!;
    expect([x, width]).toEqual([48, 672]);
    const edit = page.getByRole("button", { name: "Edit", exact: true });
    expect((await edit.boundingBox())!.width).toBeLessThan(200);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  }
});

const TIME = "?task=count&time=time-17";
/** Which of a page's text is seen now, and not waiting behind another one. */
const seen = (page: Page, words: RegExp) =>
  page.getByTestId("synth-task-page").getByText(words).filter({
    visible: true,
  });

for (const own of [false, true])
  test(`@phone an earlier time is read by the keyboard, and Back leads to its row, the browser's one ${own}`, async ({
    page,
    isMobile,
  }) => {
    await serve(page, "question");
    await open(page);
    await page.getByRole("textbox").first().fill("Yes, but only");
    const row = page.getByRole("button", { name: /All 38 shelves/ });
    await row.focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(new RegExp(`\\${TIME}$`));
    const title = page.getByRole("heading", { name: /^Thursday, Dec 17 at/ });
    await expect(title).toBeFocused();
    await expect(seen(page, /All 38 shelves/)).toBeVisible();
    await expect(seen(page, /The third shelf/)).toHaveCount(0);
    for (const name of [/^Edit$/, /^More$/, /^Resume/, /^Request changes$/])
      await expect(page.getByRole("button", { name })).toHaveCount(0);
    // Its history is read there, too, and leads back to it.
    await page.getByRole("button", { name: "History" }).press("Enter");
    await expect(page.getByRole("heading", { name: "History" })).toBeFocused();
    expect(page.url()).toMatch(/assignment=history$/);
    await page.goBack();
    await expect(title).toBeFocused();
    if (own || !isMobile) await page.goBack();
    else await page.getByRole("button", { name: "Task", exact: true }).click();
    await expect(row).toBeFocused();
    await expect(page.getByRole("textbox").first()).toHaveValue(
      "Yes, but only",
    );
  });

test("@phone the address a piece of work had leads to where it is read now", async ({
  page,
}) => {
  const server = await serve(page, "done");
  server.work = { ...server.work, task: { id: "count", time: null } };
  await page.goto(`${TAB}&work=${OLDER}`);
  await expect(seen(page, /All 38 shelves/)).toBeVisible({ timeout: 30_000 });
  expect(new URL(page.url()).search).toBe(
    `?task=count&from=${NOVA}&time=time-17`,
  );
  await page.goto(`${TAB}&work=${PIECE}`);
  await expect(seen(page, /All 40 shelves/)).toBeVisible();
  expect(new URL(page.url()).search).toBe(`?task=count&from=${NOVA}`);
});

for (const zh of [false, true])
  test(`@phone an earlier time fits, and with large text the buttons stay in one row, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await serve(page, "done", { zh });
    await page.goto(LIST + TIME);
    await expect(seen(page, /All 38 shelves/)).toBeVisible({ timeout: 30_000 });
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const widths = isMobile ? [320, 360] : [768, 1024, 1280];
    for (const width of widths) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(() => wide(page)).toBeLessThanOrEqual(0);
      expect(await sticksOut(page, "synth-task-page")).toEqual([]);
    }
    await open(page);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    for (const width of widths) {
      await page.setViewportSize({ width, height: 800 });
      const tops = await page
        .getByTestId("synth-task-page")
        .locator("footer > button")
        .evaluateAll((buttons) =>
          buttons.map((button) => {
            const { top, height } = button.getBoundingClientRect();
            return [
              Math.round(top),
              button.scrollWidth <= button.clientWidth,
              height < 100,
            ];
          }),
        );
      expect(tops).toHaveLength(2);
      expect(tops[0]).toEqual(tops[1]);
      expect(tops[0]!.slice(1)).toEqual([true, true]);
    }
  });

test("@phone older times that do not come leave the focus on their button", async ({
  page,
}) => {
  await serve(page, "done");
  await page.route("**/api/synth-tasks/*/earlier*", (route) =>
    route.request().url().includes("cursor=more")
      ? route.fulfill({ status: 503, json: { detail: "x" } })
      : route.fulfill({ json: { times: EARLIER, next_cursor: "more" } }),
  );
  await open(page);
  const older = page.getByRole("button", { name: "Show older" });
  await older.focus();
  await page.keyboard.press("Enter");
  const again = page
    .getByRole("region", { name: "Earlier" })
    .getByRole("button", { name: "Try again" });
  await expect(again).toBeFocused();
});

test("@phone the settings of a synth say what its scheduled tasks do", async ({
  page,
}) => {
  await serve(page, "done");
  await page.goto(`/workspace/instances?instance=${NOVA}&tab=settings`);
  await expect(
    page.getByText(/and at the times of its scheduled tasks\.$/),
  ).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: /^Pause…/ }).click();
  await expect(
    page
      .getByRole("dialog")
      .getByText("Its scheduled task does not run either."),
  ).toBeVisible();
});

test("@phone the keyboard opens it from the list, and Back leads to its row", async ({
  page,
  isMobile,
}) => {
  await serve(page, "done");
  await page.goto(LIST);
  const row = page.getByRole("button", { name: /^Count the shelves/ });
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\?task=count$/);
  await expect(heading(page)).toBeFocused();
  if (isMobile)
    await page.getByRole("button", { name: "Scheduled tasks" }).click();
  else await page.goBack();
  await expect(row).toBeFocused();
});

for (const own of [false, true])
  test(`@phone from the tab of its synth Back leads to its row there, the browser's one ${own}`, async ({
    page,
  }) => {
    await serve(page, "done", { mine: false });
    await page.goto(TAB);
    const row = page.getByRole("button", { name: /^Count the shelves/ });
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.focus();
    await page.keyboard.press("Enter");
    await expect(heading(page)).toBeFocused();
    expect(new URL(page.url()).search).toBe(`?task=count&from=${NOVA}`);
    // A colleague has nothing to press.
    await expect(
      page.getByRole("button", { name: "More", exact: true }),
    ).toHaveCount(0);
    if (own) await page.goBack();
    else
      await page
        .getByRole("button", { name: "Tasks", exact: true })
        .press("Enter");
    await expect(page).toHaveURL(new RegExp(`tab=work$`));
    await expect(row).toBeFocused();
  });

test("@phone an answer half typed stays while the page follows what happens", async ({
  page,
}) => {
  const server = await serve(page, "question");
  await open(page);
  const field = page.getByRole("textbox").first();
  await field.fill("Yes, but only");
  server.task = { ...server.task, ...STATES.skipped!.task };
  await expect(page.getByText(/^Skipped today at/)).toBeVisible({
    timeout: 15_000,
  });
  await expect(field).toHaveValue("Yes, but only");
  await expect(field).toBeFocused();
});

test("@phone a lost answer is asked for again as the same act, and a refusal is said", async ({
  page,
}) => {
  const server = await serve(page, "done");
  server.answers = [
    null,
    { status: 409, json: { detail: "x", reason: "synth-paused" } },
  ];
  await open(page);
  await page.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("button", { name: /^Run now/ }).click();
  const alert = page.getByTestId("synth-task-page").getByRole("alert");
  await expect(alert).toBeFocused();
  await alert.getByRole("button", { name: "Try again" }).click();
  await expect(alert).toContainText("Nova is paused");
  await expect(alert).toBeFocused();
  expect(server.sent).toHaveLength(2);
  expect(server.sent[1]).toEqual(server.sent[0]);
  expect(server.sent[0]!.path).toMatch(/\/synth-tasks\/count\/run$/);
});

test("@phone it is withdrawn after a question, by the keyboard alone", async ({
  page,
}) => {
  const server = await serve(page, "done");
  await open(page);
  const more = page.getByRole("button", { name: "More", exact: true });
  await more.press("Enter");
  await page.getByRole("button", { name: "Withdraw…" }).press("Enter");
  const asks = page.getByRole("dialog", { name: "Withdraw this task?" });
  const cancel = asks.getByRole("button", { name: "Cancel" });
  await expect(cancel).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(asks).toHaveCount(0);
  await expect(more).toBeFocused();
  expect(server.sent).toEqual([]);
  await more.press("Enter");
  await page.getByRole("button", { name: "Withdraw…" }).press("Enter");
  server.task = {
    ...server.task,
    withdrawn: { by: "default", at: at(24) },
    acts: [],
  };
  await asks.getByRole("button", { name: "Withdraw" }).press("Enter");
  await expect(page.getByText(/^Withdrawn by you, today\.$/)).toBeVisible();
  await expect(more).toHaveCount(0);
  await expect(page.getByText(/All 40 shelves are counted/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Request changes" }),
  ).toHaveCount(0);
});

test("@phone withdrawn elsewhere, it leaves the changes being typed to copy", async ({
  page,
}) => {
  const server = await serve(page, "done");
  await open(page);
  const ask = page.getByRole("button", { name: "Request changes" });
  await ask.press("Enter");
  const asks = page.getByRole("dialog", { name: "Request changes" });
  const field = asks.getByRole("textbox");
  await field.fill("Count them by hand");
  server.task = {
    ...server.task,
    withdrawn: { by: "default", at: at(24) },
    acts: [],
  };
  const said = asks.getByRole("alert");
  await expect(said).toHaveText(
    "The task was withdrawn, so it does not run any more. You can still copy what you typed.",
    { timeout: 15_000 },
  );
  await expect(said).toBeInViewport({ ratio: 1 });
  await expect(field).toBeFocused();
  await expect(field).toHaveValue("Count them by hand");
  await expect(field).toHaveAttribute("readonly");
  await expect(asks.getByRole("button", { name: /^Send/ })).toHaveCount(0);
  await asks.getByRole("button", { name: "Cancel" }).press("Enter");
  await expect(asks).toHaveCount(0);
  await expect(ask).toHaveCount(0);
  await expect(page.locator("[data-task-box] [tabindex='-1']")).toBeFocused();
  expect(server.sent).toEqual([]);
});

test("@phone it is opened to everyone after a question, by the keyboard alone", async ({
  page,
}) => {
  const server = await serve(page, "done");
  await open(page);
  const control = page.getByRole("switch", { name: "Open to everyone" });
  const asks = page.getByRole("dialog", { name: "Open to everyone?" });
  const line = heading(page).locator("..");
  await expect(line).toContainText("Nova · Only you · Given by you");
  for (const leave of [
    () => page.keyboard.press("Enter"),
    () => page.keyboard.press("Escape"),
    () => page.goBack(),
  ]) {
    await control.press("Space");
    await expect(asks.getByRole("button", { name: "Cancel" })).toBeFocused();
    await expect(asks).toContainText("Today that is Casey Hall.");
    await leave();
    await expect(asks).toHaveCount(0);
    await expect(control).toBeFocused();
    await expect(control).not.toBeChecked();
  }
  expect(server.sent).toEqual([]);
  await control.press("Space");
  server.task = { ...server.task, open_to_everyone: true };
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(control).toBeChecked();
  await expect(control).toBeFocused();
  await expect(line).toContainText("Nova · Open to everyone · Given by you");
  expect(server.sent).toEqual([
    {
      path: "/api/synth-tasks/count/open-to-everyone",
      body: { open: true },
    },
  ]);
});

test("@phone everyone is asked at a question, by the keyboard alone, and what was typed stays", async ({
  page,
}) => {
  const server = await serve(page, "question");
  await open(page);
  const field = page.getByRole("textbox").first();
  await field.fill("Yes, but only");
  const ask = page.getByRole("button", { name: "Ask everyone", exact: true });
  const asks = page.getByRole("dialog", { name: "Ask everyone?" });
  for (const leave of [
    () => page.keyboard.press("Enter"),
    () => page.keyboard.press("Escape"),
    () => page.goBack(),
  ]) {
    await ask.press("Enter");
    await expect(asks.getByRole("button", { name: "Cancel" })).toBeFocused();
    await expect(asks).toContainText("Today that is Casey Hall.");
    await leave();
    await expect(asks).toHaveCount(0);
    await expect(ask).toBeFocused();
  }
  expect(server.sent).toEqual([]);
  // It was not stored, or that is not known until it is read again.
  for (const status of [0, 500, 409]) {
    server.answers = [status ? { status, json: { detail: "x" } } : null];
    await ask.press("Enter");
    await expect(asks.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/^That did not work/)).toBeVisible();
    await expect(ask).toBeFocused();
  }
  server.sent.length = 0;
  await ask.press("Enter");
  await expect(asks.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(
    page.getByText(
      "Everyone who can use Nova is asked. The first answer is enough.",
    ),
  ).toBeFocused();
  await expect(ask).toHaveCount(0);
  await expect(field).toHaveValue("Yes, but only");
  await expect(
    page.getByRole("switch", { name: "Open to everyone" }),
  ).toBeChecked();
  expect(server.sent).toEqual([
    { path: "/api/synth-tasks/count/open-to-everyone", body: { open: true } },
  ]);
});

for (const zh of [false, true])
  test(`@phone a question fits large text, for the giver and for a colleague, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    for (const mine of [true, false]) {
      await serve(page, "question", { zh, mine });
      await open(page);
      await page.setViewportSize({ width: isMobile ? 320 : 1120, height: 640 });
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      const names = mine
        ? zh
          ? ["保存并恢复执行", "仅保存", "询问所有人"]
          : ["Save and resume", "Save only", "Ask everyone"]
        : [zh ? "保存并恢复执行" : "Save and resume"];
      for (const name of names) {
        const button = page.getByRole("button", { name, exact: true });
        await button.scrollIntoViewIfNeeded();
        expect(
          await button.evaluate(
            (element) => element.scrollWidth <= element.clientWidth,
          ),
        ).toBe(true);
      }
      expect(await sticksOut(page, "synth-task-page")).toEqual([]);
      expect(await wide(page)).toBeLessThanOrEqual(0);
      await page.unrouteAll({ behavior: "ignoreErrors" });
    }
  });

test("@phone while it is edited the same question is asked, and Back leaves only that", async ({
  page,
}) => {
  const server = await serve(page, "done");
  await open(page);
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const words = page.getByRole("textbox").first();
  await words.fill("Count the boxes.");
  const control = page.getByRole("switch", { name: "Open to everyone" });
  const asks = page.getByRole("dialog", { name: "Open to everyone?" });
  await control.click();
  await expect(asks).toBeVisible();
  await page.goBack();
  await expect(asks).toHaveCount(0);
  await expect(words).toHaveValue("Count the boxes.");
  await expect(control).toBeFocused();
  await control.click();
  await asks.getByRole("button", { name: "Open to everyone" }).click();
  await expect(control).toBeChecked();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(heading(page)).toBeVisible();
  expect(server.sent.map(({ path }) => path)).toEqual([
    "/api/synth-tasks/count",
    "/api/synth-tasks/count/open-to-everyone",
  ]);
});

for (const zh of [false, true])
  test(`@phone the question before opening it fits large text, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await serve(page, "done", { zh });
    await open(page);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    await page.setViewportSize({ width: isMobile ? 320 : 768, height: 640 });
    await page.getByRole("switch").click();
    const asks = page.getByRole("dialog");
    // It comes last and moves the buttons down.
    await expect(asks).toContainText("Casey Hall");
    for (const button of await asks.getByRole("button").all()) {
      await button.scrollIntoViewIfNeeded();
      await expect(button).toBeInViewport({ ratio: 1 });
    }
    expect(await wide(page)).toBeLessThanOrEqual(0);
  });

for (const zh of [false, true])
  test(`@phone leaving after it was only closed can be answered with large text, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    const server = await serve(page, "done", { zh });
    server.task = { ...server.task, open_to_everyone: true };
    server.answers = [
      { status: 200, json: {} },
      { status: 422, json: { detail: "x" } },
    ];
    await open(page);
    await page
      .getByRole("button", { name: zh ? "编辑" : "Edit", exact: true })
      .click();
    await page.getByRole("textbox").first().fill("Count the boxes.");
    await page.getByRole("switch").click();
    await page
      .getByRole("button", { name: zh ? "保存" : "Save", exact: true })
      .click();
    await expect(page.locator('form [role="alert"]')).toBeVisible();
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    await page.setViewportSize({ width: isMobile ? 320 : 768, height: 568 });
    await page
      .getByRole("button", { name: zh ? "取消" : "Cancel", exact: true })
      .click();
    const asks = page.getByRole("dialog");
    await expect(asks).toContainText(
      zh ? "这一点已保存" : "This task is no longer open to everyone",
    );
    for (const button of await asks.getByRole("button").all()) {
      await button.scrollIntoViewIfNeeded();
      // Nothing lies over it, and its words stay inside.
      expect(
        await button.evaluate((element) => {
          const { left, right, top, bottom } = element.getBoundingClientRect();
          const middle = (left + right) / 2;
          return (
            element.scrollWidth <= element.clientWidth &&
            [top + 4, bottom - 4].every((y) =>
              element.contains(document.elementFromPoint(middle, y)),
            )
          );
        }),
      ).toBe(true);
    }
    expect(await wide(page)).toBeLessThanOrEqual(0);
  });

test("@phone a copy opens the form with its words", async ({ page }) => {
  await serve(page, "done");
  await open(page);
  await page.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("button", { name: /^Make a copy/ }).click();
  await expect(page.getByRole("textbox").first()).toHaveValue(
    /^Count the shelves in the back room and compare/,
  );
  await page.goBack();
  await expect(heading(page)).toBeFocused();
});

test.describe("where the task is at home", () => {
  test.use({ timezoneId: zone });
  for (const zh of [false, true])
    test(`@phone pictures of the page, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(!PICTURES, "Nobody asked for pictures");
      test.setTimeout(150_000);
      const sizes = isMobile
        ? [["phone", 390, 844] as const]
        : ([
            ["desk", 1120, 760],
            ["tablet", 820, 1100],
          ] as const);
      for (const [size, width, height] of sizes)
        for (const [name, state, how] of [
          ["26", "done", {}],
          ["27", "done", { mine: false, from: true }],
          ["28", "question", {}],
          ["29", "skipped", {}],
          ["30", "failed", {}],
          ["31", "paused", {}],
          ["32", "off", {}],
          ["33", "long", {}],
          ["34", "done", { menu: "more" }],
          ["35", "done", { menu: "withdraw" }],
          ["36", "done", { end: true }],
          ["open", "done", { menu: "open" }],
          ["ask", "question", { menu: "ask" }],
          ["asked", "question", { mine: false }],
        ] as [
          string,
          string,
          { mine?: boolean; from?: boolean; menu?: string; end?: boolean },
        ][]) {
          await page.setViewportSize({ width, height });
          await serve(page, state, { zh, mine: how.mine });
          await open(page, how.from);
          await page.waitForTimeout(600);
          if (how.menu === "open") await page.getByRole("switch").click();
          else if (how.menu === "ask")
            await page
              .getByRole("button", { name: zh ? "询问所有人" : "Ask everyone" })
              .click();
          else if (how.menu)
            await page
              .getByRole("button", { name: zh ? "更多" : "More", exact: true })
              .click();
          if (how.menu === "withdraw")
            await page
              .getByRole("button", { name: zh ? "撤回…" : "Withdraw…" })
              .click();
          if (how.end)
            await page
              .locator("[data-synth-detail-scroll]")
              .evaluate((element) => element.scrollTo(0, 99_999));
          await page.waitForTimeout(400);
          await page.screenshot({
            path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${size}.png`,
          });
          await page.unrouteAll({ behavior: "ignoreErrors" });
        }
      for (const [size, width, height] of sizes) {
        await page.setViewportSize({ width, height });
        await serve(page, "done", { zh });
        await openOwn(page);
        await page.waitForTimeout(600);
        await page.screenshot({
          path: `${PICTURES}/own-${zh ? "zh" : "en"}-${size}.png`,
        });
        for (const [name, address, press] of [
          ["39", LIST + TIME, ""],
          ["39-failed", `${LIST}?task=count&time=time-15`, ""],
          [
            "40",
            `/workspace/instances?instance=${NOVA}&tab=settings`,
            zh ? "暂停…" : "Pause…",
          ],
        ] as const) {
          await page.goto(address);
          await page.waitForTimeout(1500);
          if (press) {
            await page.getByText(press, { exact: true }).click();
            await page.waitForTimeout(500);
          }
          await page.screenshot({
            path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${size}.png`,
          });
        }
        await page.unrouteAll({ behavior: "ignoreErrors" });
      }
    });
});

// The dialog gives the focus back while the answer is still out, so a button
// that cannot have the focus then loses it, however late the answer is.
test("@phone the button keeps the focus while everyone is being asked, and asks once", async ({
  page,
}) => {
  const server = await serve(page, "question");
  await open(page);
  let answer: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route("**/api/synth-tasks/**/open-to-everyone", async (route) => {
    await held;
    await route.fallback();
  });
  server.answers = [{ status: 409, json: { detail: "x" } }];
  const ask = page.getByRole("button", { name: "Ask everyone", exact: true });
  const asks = page.getByRole("dialog", { name: "Ask everyone?" });
  await ask.press("Enter");
  await expect(asks.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(asks).toHaveCount(0);
  await expect(ask).toHaveAttribute("aria-busy", "true");
  await expect(ask).toBeFocused();
  // It cannot be pressed twice.
  await expect(ask).toBeDisabled();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  answer();
  await expect(page.getByText(/^That did not work/)).toBeVisible();
  await expect(ask).toBeFocused();
  expect(server.sent).toHaveLength(1);
});
