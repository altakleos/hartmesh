import { expect, test, type Page } from "@playwright/test";

import type { WorkRecord } from "../../src/core/agent-instances/api";
import type { SynthTask } from "../../src/core/synth-tasks/api";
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
    { id: "2", name: "Order what is missing", state: "question" },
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

async function open(
  page: Page,
  address: string,
  { zh = false, mine = true, empty = false, closed = false, limit = 20 } = {},
) {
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
}

const wide = (page: Page) =>
  page.evaluate(
    () =>
      document.documentElement.scrollWidth -
      document.documentElement.clientWidth,
  );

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
  test(`@phone while tasks of synths are closed the pages ask for nothing new and say what they said, Chinese ${zh}`, async ({
    page,
  }) => {
    const asked: string[] = [];
    page.on("request", (request) => {
      const { pathname } = new URL(request.url());
      if (/^\/api\/(attention|tasks|synth-tasks)\b|\/tasks$/.test(pathname))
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
    const tab = page.getByRole("tab", { name: zh ? "任务" : "Assignments" });
    await expect(tab).toBeVisible();
    await expect(
      page.getByRole("button", { name: /^Read the new lease/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", {
        name: zh ? "新建任务" : "New assignment",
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
      const size = isMobile
        ? { width: 360, height: 900 }
        : { width: 1120, height: 900 };
      await page.setViewportSize(size);
      for (const [name, address, how] of [
        ["20", LIST, { empty: true }],
        ["21", LIST, {}],
        ["22", LIST, { limit: 4 }],
        ["23", TAB, {}],
        ["24", TAB, { empty: true }],
        ["25", TAB, { mine: false }],
      ] as const) {
        await open(page, address, { zh, ...how });
        await page.screenshot({
          path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${isMobile ? "phone" : "desk"}.png`,
        });
        await page.unrouteAll({ behavior: "ignoreErrors" });
      }
    });
});
