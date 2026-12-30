import { expect, test, type Page } from "@playwright/test";

import type { WorkRecord } from "../../src/core/agent-instances/api";
import type { OthersTask, SynthTask } from "../../src/core/synth-tasks/api";
import { workRecord } from "../fixtures/agent-work";
import { synthDetail } from "../fixtures/synth";
import { ownTask, synthTask, taskTime } from "../fixtures/synth-tasks";

import { mockLangGraphAPI } from "./utils/mock-api";

const NOVA = "a".repeat(32);
const LIST = "/workspace/scheduled-tasks";
const TAB = `/workspace/instances?instance=${NOVA}&tab=work`;
// Pictures for looking at, only when somebody asks for them.
const PICTURES = process.env.TASK_FORM_PICTURES;

const nova = { id: NOVA, name: "Nova", status: "active", owner_id: "default" };
const at = (day: number) => `2026-12-${day}T15:00:00Z`;
const last = (day: number) => taskTime({ at: at(day) });
const zone = "America/Denver";
const daily = { schedule_type: "cron", schedule_spec: { cron: "0 8 * * *" } };
const own = [
  ownTask({
    id: "own-1",
    title: "Summary of the open repairs",
    timezone: zone,
    ...(daily as object),
    next_run_at: at(25),
  }),
  ownTask({
    id: "own-2",
    title: "Prices of the suppliers",
    timezone: zone,
    status: "paused",
    next_run_at: null,
  }),
];
const once = { schedule_type: "once", next_run_at: null } as const;
const timed = (owner: string): SynthTask[] =>
  [
    {
      id: "1",
      name: "Count the shelves",
      new_result: owner === "default",
    },
    {
      id: "2",
      name: "Order what is missing",
      state: "question",
      open_to_everyone: true,
    },
    { id: "3", name: "Label the new boxes", state: "error" },
    {
      id: "4",
      name: "Compare the two label printers",
      ...once,
      status: "completed" as const,
      state: "working",
      last: last(24),
    },
    {
      id: "5",
      name: "Plan the winter service",
      ...once,
      status: "completed" as const,
      state: "result",
      last: last(18),
      ended_at: at(18),
    },
    {
      id: "6",
      name: "Check the returned parts",
      status: "paused" as const,
      off: { reason: "new_owner", at: at(20), previous_owner: "casey" },
    },
  ].map((task) =>
    synthTask({
      synth: { ...nova, owner_id: owner },
      timezone: zone,
      next_run_at: at(28),
      work_id: task.id.repeat(32),
      ...task,
    }),
  );
const work: WorkRecord[] = [
  { id: "7", objective: "Write to the landlord about the ramp" },
  {
    id: "8",
    objective: "Read the new lease",
    status: "submitted" as const,
  },
  {
    id: "9",
    objective: "Find a second carrier",
    status: "cancelled" as const,
    withdrawn_at: at(15),
  },
].map(({ id, ...rest }) => ({
  ...workRecord(),
  instance_id: NOVA,
  creator_id: "casey",
  attempt: null,
  ...rest,
  id: id.repeat(32),
}));

/** Closed ones, of which the synth's owner hears no more than this. */
const closedOnes = (): OthersTask[] =>
  (
    [
      ["d", "waiting", 23],
      ["e", "working", 24],
      ["f", "did-not-finish", 22],
    ] as const
  ).map(([id, state, day]) => ({
    id: id.repeat(32),
    giver_id: "casey",
    given_at: at(21),
    state,
    at: at(day),
    attempt: state === "working" ? "one" : null,
  }));

async function open(
  page: Page,
  address: string,
  {
    zh = false,
    mine = true,
    empty = false,
    closed = false,
    limit = 20,
    overdue = false,
  } = {},
) {
  let others = closedOnes();
  mockLangGraphAPI(page);
  await page.clock.setFixedTime(new Date("2026-12-24T16:00:00Z"));
  const owner = mine ? "default" : "casey";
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
        scheduled_tasks: { max_active_tasks_per_user: limit },
        ...(closed ? {} : { synth_tasks: true }),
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
  const tasks = empty ? [] : timed(owner);
  if (overdue) tasks[0]!.next_run_at = at(23);
  await page.route("**/api/tasks/scheduled", (route) =>
    route.fulfill({
      json: {
        tasks: empty
          ? []
          : [
              ...own.map((task) => ({ ...task, synth: null, shared: false })),
              ...tasks,
            ],
      },
    }),
  );
  await page.route("**/api/agent-instances**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith(closed ? "/work" : "/tasks")) {
      const ended = url.searchParams.get("state") === "finished";
      const rows = empty
        ? []
        : work.filter(({ status }) => (status === "cancelled") === ended);
      return route.fulfill({
        json: {
          work: rows,
          total: rows.length,
          next_cursor: null,
          ...(closed ? {} : { tasks }),
        },
      });
    }
    if (path.endsWith("/others-tasks") && mine)
      return route.fulfill({ json: { tasks: empty ? [] : others } });
    const [, stopped] = /\/others-tasks\/(\w+)\/stop$/.exec(path) ?? [];
    if (stopped) {
      others = others.map((task) =>
        task.id === stopped
          ? { ...task, state: "stopping", at: null, attempt: null }
          : task,
      );
      return route.fulfill({
        json: others.find(({ id }) => id === stopped),
      });
    }
    if (path.endsWith("/agent-instances"))
      return route.fulfill({ json: { instances: [] } });
    if (path.endsWith("/notices"))
      return route.fulfill({ json: { new_for_me: 0, ownerless: null } });
    if (path.endsWith("/definition"))
      return route.fulfill({
        json: { settings: { work_policy: { review_required: true } } },
      });
    if (path.endsWith(NOVA))
      return route.fulfill({
        json: synthDetail({
          id: NOVA,
          name: "Nova",
          owner_id: owner,
          access: mine ? "owner" : "shared",
        }),
      });
    const one = work.find(({ id }) => path.endsWith(`/work/${id}`));
    return one
      ? route.fulfill({ json: one })
      : route.fulfill({ status: 404, json: {} });
  });
  if (zh)
    await page.addInitScript(() => {
      document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    });
  if (closed)
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({ json: own }),
    );
  await page.goto(address);
  if (closed) return;
  if (!empty)
    await expect(
      page.getByRole("button", { name: /^Count the shelves/ }),
    ).toBeVisible({ timeout: 30_000 });
  else
    await expect(
      page.getByText(/^(A (scheduled )?task is|(定时)?任务是)/),
    ).toBeVisible({ timeout: 30_000 });
  return tasks;
}

for (const overdue of [false, true])
  test(`@phone reading a result elsewhere keeps the next row in place (${overdue ? "overdue" : "upcoming"})`, async ({
    page,
  }) => {
    await page.clock.install();
    await page.setViewportSize({ width: 360, height: 740 });
    const tasks = await open(page, LIST, { overdue });
    const row = page.getByRole("button", { name: /^Count the shelves/ });
    const following = page.getByRole("button", {
      name: /^Label the new boxes/,
    });
    await expect(row).toHaveAccessibleName(/New result/);
    await page.evaluate(() => document.fonts.ready.then(() => true));
    await row.focus();
    const before = await following.boundingBox();
    expect(before).not.toBeNull();
    tasks![0]!.new_result = false;
    await page.clock.fastForward(16_000);
    await expect(row).not.toHaveAccessibleName(/New result/);
    await expect(row).toBeFocused();
    expect(await following.boundingBox()).toEqual(before);
  });

const wide = (page: Page) =>
  page.evaluate(
    () =>
      document.documentElement.scrollWidth -
      document.documentElement.clientWidth,
  );

/** Every button of the open dialog can be seen whole, and no two cover each other. */
async function dialogFits(page: Page) {
  expect(await wide(page)).toBeLessThanOrEqual(0);
  // It slides in.
  await page
    .getByRole("dialog")
    .evaluate((root) =>
      Promise.all(
        root.getAnimations({ subtree: true }).map(({ finished }) => finished),
      ).then(() => undefined),
    );
  const { boxes, screen } = await page.getByRole("dialog").evaluate((root) => ({
    boxes: [root, ...root.querySelectorAll("button")].map((element) => {
      // A dialog that is higher than the screen scrolls.
      element.scrollIntoView({ block: "nearest" });
      const { left, right, top, bottom } = element.getBoundingClientRect();
      const cut = element.scrollWidth - element.clientWidth;
      const above = element === root ? 0 : root.scrollTop;
      return {
        name: element.textContent,
        seen: element === root || (top >= 0 && bottom <= window.innerHeight),
        left,
        right,
        top: top + above,
        bottom: bottom + above,
        cut,
      };
    }),
    screen: { width: window.innerWidth, height: window.innerHeight },
  }));
  expect(boxes).toHaveLength(4);
  for (const box of boxes) {
    expect(box).toEqual({ ...box, cut: 0 });
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(screen.width);
    expect(box.seen).toBe(true);
  }
  expect(boxes[0]!.top).toBeGreaterThanOrEqual(0);
  expect(boxes[0]!.bottom).toBeLessThanOrEqual(screen.height);
  // What scrolls goes beneath the title, and does not come out above it.
  expect(
    await page.getByRole("dialog").evaluate((root) => {
      root.scrollTop = root.scrollHeight;
      const { left, width, top } = root.getBoundingClientRect();
      return [2, 10, 20].map((down) =>
        document
          .elementFromPoint(left + width / 2, top + down)
          ?.getAttribute("data-slot"),
      );
    }),
  ).toEqual(["dialog-title", "dialog-title", "dialog-title"]);
  const [, ...buttons] = boxes;
  for (const [index, one] of buttons.entries())
    for (const two of buttons.slice(index + 1))
      expect(
        one.right <= two.left + 1 ||
          two.right <= one.left + 1 ||
          one.bottom <= two.top + 1 ||
          two.bottom <= one.top + 1,
      ).toBe(true);
}

test("large text beside the menu leaves room for one of list and task, and Back leads between them", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1120, height: 800 });
  await open(page, TAB);
  const row = page.locator(`[data-assignment-row="${"8".repeat(32)}"]`);
  const heading = page.getByRole("heading", { name: "Read the new lease" });
  const back = page.getByRole("link", { name: "Tasks", exact: true });
  await row.click();
  // With text of the usual size both stand side by side.
  await expect(heading).toBeFocused();
  await expect(row).toBeVisible();
  await expect(back).toBeHidden();
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await expect(row).toBeHidden();
  await expect(heading).toBeVisible();
  const { width } = (await heading.boundingBox())!;
  expect(width).toBeGreaterThan(400);
  await back.click();
  await expect(row).toBeVisible();
  await expect(heading).toBeHidden();
  expect(await wide(page)).toBeLessThanOrEqual(0);
  await row.click();
  await expect(heading).toBeFocused();
  await expect(row).toBeHidden();
});

for (const zh of [false, true])
  test(`@phone the question before stopping one's own task fits in large text, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await open(page, TAB, { zh });
    await page.route(`**/work/${"7".repeat(32)}`, (route) =>
      route.fulfill({
        json: { ...work[0], attempt: workRecord().attempt },
      }),
    );
    await page.locator(`[data-assignment-row="${"7".repeat(32)}"]`).click();
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    await page
      .getByRole("button", { name: zh ? "停止" : "Stop", exact: true })
      .click();
    for (const width of isMobile ? [320, 360, 390] : [800, 1120]) {
      await page.setViewportSize({ width, height: 800 });
      await dialogFits(page);
    }
  });

for (const zh of [false, true])
  for (const address of [LIST, TAB])
    test(`@phone ${address === LIST ? "the scheduled tasks fit" : "the tasks of a synth fit"}, with large text, too, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      await page.setViewportSize(
        isMobile ? { width: 320, height: 640 } : { width: 1120, height: 800 },
      );
      await open(page, address, { zh });
      expect(await wide(page)).toBeLessThanOrEqual(0);
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      expect(await wide(page)).toBeLessThanOrEqual(0);
      const row = page.getByRole("button", { name: /^Count the shelves/ });
      await row.scrollIntoViewIfNeeded();
      const box = (await row.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(isMobile ? 320 : 1120);
      // Every line of the row stays inside of it.
      expect(
        await row.evaluate((element) =>
          [...element.querySelectorAll("[data-line]")].every(
            (line) => line.scrollWidth <= line.clientWidth + 1,
          ),
        ),
      ).toBe(true);
    });

for (const zh of [false, true])
  for (const empty of [false, true])
    test(`@phone the button for a new one holds its words in large text, empty ${empty}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      await open(page, LIST, { zh, empty });
      const buttons = page
        .getByRole("button", {
          name: zh ? "新建定时任务" : "New scheduled task",
        })
        .filter({ visible: true });
      // Large enough for a finger, before the text is.
      await expect(buttons.first()).toBeVisible();
      expect((await buttons.first().boundingBox())!.height).toBeGreaterThan(
        isMobile ? 43.5 : 35.5,
      );
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      const heading = page.locator("header [data-theme-heading]");
      for (const width of isMobile ? [320, 360] : [1024, 1120, 1280]) {
        await page.setViewportSize({ width, height: 800 });
        await expect(buttons.first()).toBeVisible();
        await expect.poll(() => wide(page)).toBeLessThanOrEqual(0);
        const title = (await heading.boundingBox())!;
        for (const button of await buttons.all()) {
          await button.scrollIntoViewIfNeeded();
          // The words themselves: a button too small for them lets them out.
          const words = await button.evaluate((element) => {
            const range = document.createRange();
            range.selectNodeContents(element);
            const { left, right, top, bottom } = range.getBoundingClientRect();
            const box = element.getBoundingClientRect();
            return {
              left,
              right,
              top,
              inside:
                left >= box.left &&
                right <= box.right &&
                top >= box.top &&
                bottom <= box.bottom,
            };
          });
          expect(words.inside).toBe(true);
          expect(words.left).toBeGreaterThanOrEqual(0);
          expect(words.right).toBeLessThanOrEqual(width);
          expect(
            words.left >= title.x + title.width ||
              words.top >= title.y + title.height,
          ).toBe(true);
        }
      }
    });

test("@phone the keyboard opens a synth's task, and Back leads to its row", async ({
  page,
}) => {
  await open(page, TAB);
  const row = page.getByRole("button", { name: /^Read the new lease/ });
  await row.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(`work=${"8".repeat(32)}`));
  await page.goBack();
  await expect(row).toBeFocused();
});

for (const zh of [false, true])
  test(`@phone the keyboard stops somebody else's closed task, and it all fits in large text, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    await page.setViewportSize(
      isMobile ? { width: 320, height: 640 } : { width: 1120, height: 800 },
    );
    await open(page, TAB, { zh });
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const fits = async () => {
      expect(await wide(page)).toBeLessThanOrEqual(0);
      expect(
        await page
          .locator("main")
          .first()
          .evaluate((root) =>
            [...root.querySelectorAll("p, h1, h2, button")]
              .filter((element) => {
                const { width, right } = element.getBoundingClientRect();
                return width > 1 && right > window.innerWidth + 1;
              })
              .map((element) => element.textContent),
          ),
      ).toEqual([]);
    };
    const row = page.getByRole("button", {
      name: zh ? /^Casey Hall 的任务.*开始工作/ : /^Casey Hall's task.*Working/,
    });
    await fits();
    await row.focus();
    await page.keyboard.press("Enter");
    const heading = page.getByRole("heading", {
      name: zh ? "Casey Hall 的任务" : "Casey Hall's task",
    });
    await expect(heading).toBeFocused();
    await fits();
    const stop = page.getByRole("button", {
      name: zh ? "停止" : "Stop",
      exact: true,
    });
    await page.keyboard.press("Tab");
    await expect(stop).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: zh ? "继续工作" : "Keep working" }),
    ).toBeFocused();
    await dialogFits(page);
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    // The button is gone; what came of it is what is read next.
    await expect(page.getByTestId("others-task")).toBeFocused();
    await expect(page.getByTestId("others-task")).toContainText(
      zh ? "正在停止Nova的工作" : "Stopping Nova.",
    );
    await expect(stop).toHaveCount(0);
    await fits();
    await page.goBack();
    await expect(
      page.locator(`[data-assignment-row="${"e".repeat(32)}"]`),
    ).toBeFocused();
  });

for (const zh of [false, true])
  test(`@phone while tasks of synths are closed the pages ask for nothing new, Chinese ${zh}`, async ({
    page,
  }) => {
    const asked: string[] = [];
    page.on("request", (request) => {
      const { pathname } = new URL(request.url());
      if (
        /^\/api\/(attention|tasks|synth-tasks)\b|\/(others-)?tasks$/.test(
          pathname,
        )
      )
        asked.push(pathname);
    });
    await open(page, LIST, { zh, closed: true });
    await expect(
      page
        .getByRole("button", {
          name: zh ? "新建任务" : "New task",
          exact: true,
        })
        .filter({ visible: true }),
    ).toBeVisible();
    await expect(page.getByText(/^(Nova|HartMesh) · /)).toHaveCount(0);
    await page.goto(TAB);
    const tab = page.getByRole("tab", { name: zh ? "任务" : "Tasks" });
    await expect(tab).toBeVisible();
    await expect(
      page.getByRole("button", { name: /^Read the new lease/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", {
        name: zh ? "新建任务" : "New task",
        exact: true,
      }),
    ).toBeVisible();
    await page.goto("/workspace/attention");
    await expect(
      page.getByText(
        zh
          ? "当 Synth 需要你提供文件、信息或作出决定时，问题会显示在这里。"
          : "When a synth needs a file, a fact or a decision from you, the question appears here.",
      ),
    ).toBeVisible();
    expect(asked).toEqual([]);
  });

test.describe("where the tasks are at home", () => {
  test.use({ timezoneId: zone });
  for (const zh of [false, true])
    test(`@phone pictures of the lists, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(!PICTURES, "Nobody asked for pictures");
      test.setTimeout(120_000);
      const sizes = isMobile
        ? { phone: { width: 360, height: 1100 } }
        : {
            desk: { width: 1120, height: 1100 },
            tablet: { width: 800, height: 1100 },
          };
      for (const [size, viewport] of Object.entries(sizes)) {
        await page.setViewportSize(viewport);
        for (const [name, address, how] of [
          ["20", LIST, { empty: true }],
          ["21", LIST, {}],
          ["22", LIST, { limit: 4 }],
          ["23", TAB, {}],
          ["24", TAB, { empty: true }],
          ["25", TAB, { mine: false }],
          ["60", TAB, {}],
          ["60-works", TAB, {}],
        ] as const) {
          await open(page, address, { zh, ...how });
          if (name.startsWith("60")) {
            const id = (name === "60" ? "d" : "e").repeat(32);
            await page.locator(`[data-assignment-row="${id}"]`).click();
            await expect(page.getByTestId("others-task")).toBeVisible();
          }
          await page.screenshot({
            path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${size}.png`,
          });
          await page.unrouteAll({ behavior: "ignoreErrors" });
        }
      }
    });
});
