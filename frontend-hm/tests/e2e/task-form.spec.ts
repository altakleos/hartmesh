import { expect, test, type Locator, type Page } from "@playwright/test";

import type { SynthView } from "../../src/core/agent-instances/synths";
import { workRecord } from "../fixtures/agent-work";
import { synthDetail, synthView } from "../fixtures/synth";
import { ownTask, synthTaskDetail } from "../fixtures/synth-tasks";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const NOVA = "a".repeat(32);
const VEGA = "b".repeat(32);
const RIGEL = "c".repeat(32);
// Pictures for looking at, only when somebody asks for them.
const PICTURES = process.env.TASK_FORM_PICTURES;

/** A conversation with Nova in which it proposed a task. */
const PROPOSAL = [
  { id: "human", type: "human", content: "The guide needs a look." },
  {
    id: "issuer",
    type: "ai",
    content: "",
    tool_calls: [{ id: "call", name: "propose_assignment", args: {} }],
  },
  {
    id: "proposal",
    type: "tool",
    name: "propose_assignment",
    tool_call_id: "call",
    content: "",
    artifact: {
      assignment_card: {
        version: 1,
        kind: "assignment_card",
        tool_call_id: "call",
        draft: {
          objective: "Review the installation guide",
          success_criteria: "Every gap is explained",
          due_text: "Friday afternoon",
          due_at: null,
          files: [
            `/mnt/spaces/home/conversations/${MOCK_THREAD_ID}/outputs/guide.md`,
          ],
        },
      },
    },
  },
];

async function open(
  page: Page,
  {
    zh = false,
    ready = true,
    refused = false,
    form: opens = true,
    address = "/workspace/scheduled-tasks?new=1",
  } = {},
) {
  mockLangGraphAPI(page, {
    scheduledTasks: [ownTask({ done_when: "Every shelf is counted." })],
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Installation guide",
        agent_instance: {
          id: NOVA,
          name: "Nova",
          status: "active",
          requester_id: "default",
        },
        messages: PROPOSAL,
      },
    ],
  });
  await page.clock.setFixedTime(new Date("2026-12-24T16:00:00Z"));
  const synths: SynthView[] = [
    synthView({ id: NOVA, name: "Nova", owner_id: "default" }),
    synthView({
      id: VEGA,
      name: "Vega",
      owner_id: "casey",
      access: "shared",
    }),
    synthView({
      id: RIGEL,
      name: "Rigel",
      owner_id: "default",
      sharing: "private",
    }),
  ];
  const sent: { path: string; body: Record<string, unknown> }[] = [];
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 2, per_user: 3, mine: 2 },
        },
        storage_spaces: { enabled: true },
        scheduler: { enabled: true, max_active_tasks_per_user: 20 },
        synth_tasks: ready,
      },
    }),
  );
  await page.route("**/api/tasks/scheduled", (route) =>
    route.fulfill({
      json: {
        tasks: [
          {
            ...ownTask({ done_when: "Every shelf is counted." }),
            synth: null,
            shared: false,
          },
        ],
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
  await page.route("**/api/agent-instances**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/connections")) {
      const names = path.includes(RIGEL) ? [] : ["QuickBooks", "Gmail"];
      return route.fulfill({
        json: {
          connections: names.map((name) => ({
            id: name,
            name,
            given: true,
            reason: null,
          })),
        },
      });
    }
    if (path.endsWith("/definition"))
      return route.fulfill({
        json: { settings: { work_policy: { review_required: true } } },
      });
    if (path.endsWith("/agent-instances"))
      return route.fulfill({ json: { instances: synths } });
    if (path.endsWith("/notices"))
      return route.fulfill({ json: { new_for_me: 0, ownerless: null } });
    if (path.endsWith("/participants"))
      return route.fulfill({
        json: {
          kind: "conversation",
          requester_id: "default",
          participants: [],
        },
      });
    const work = { ...workRecord(), instance_id: NOVA, attempt: null };
    if (path.endsWith("/work/start")) {
      sent.push({
        path,
        body: route.request().postDataJSON() as Record<string, unknown>,
      });
      return route.fulfill({
        status: 201,
        json: {
          work,
          refused: refused
            ? { status: 409, detail: "x", reason: "storage-busy" }
            : null,
        },
      });
    }
    if (path.endsWith(`/work/${work.id}`)) return route.fulfill({ json: work });
    const one = synths.find(({ id }) => path.endsWith(`/${id}`));
    if (one) return route.fulfill({ json: synthDetail(one) });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.route("**/api/synth-tasks/shelves", (route) => {
    if (route.request().method() === "PATCH")
      sent.push({
        path: new URL(route.request().url()).pathname,
        body: route.request().postDataJSON() as Record<string, unknown>,
      });
    return route.fulfill({
      json: synthTaskDetail({
        id: "shelves",
        objective:
          "Count the shelves in the store room. Say what is missing, and what has to be ordered this week.",
      }),
    });
  });
  await page.route("**/api/synth-tasks", (route) => {
    sent.push({
      path: new URL(route.request().url()).pathname,
      body: route.request().postDataJSON() as Record<string, unknown>,
    });
    return route.fulfill({
      status: 201,
      json: { id: "task-1", instance_id: NOVA },
    });
  });
  if (zh)
    await page.addInitScript(() => {
      document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    });
  await page.goto(address);
  if (address.includes("/chats/"))
    await page
      .getByTestId("assignment-card")
      .getByRole("button")
      .click({ timeout: 30_000 });
  const form = page.getByTestId("task-form");
  if (ready && opens) {
    if (address.includes("edit=1"))
      await expect(form.getByText(/^Nova · /)).toBeVisible();
    else
      await expect(form.locator(`option[value="${NOVA}"]`)).toHaveText(
        zh ? "Nova · 共享" : "Nova · Shared",
      );
    if (!/chats|assignment=new/.test(address))
      await expect(form.getByTestId("schedule-preview")).toBeVisible();
  }
  return { form, sent };
}

/** No part sticks out at the side, and both buttons are in reach. */
async function fits(page: Page) {
  const form = page.getByTestId("task-form");
  expect(
    await form.evaluate((root) => {
      const edge = root.getBoundingClientRect();
      return [...root.querySelectorAll<HTMLElement>("*")]
        .filter((part) => {
          const box = part.getBoundingClientRect();
          return (
            box.width > 1 &&
            (box.right > edge.right + 1 || box.left < edge.left - 1)
          );
        })
        .map((part) => part.outerHTML.slice(0, 120));
    }),
  ).toEqual([]);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);
  for (const button of await form
    .locator(":scope > div:last-of-type button")
    .all())
    await expect(button).toBeInViewport({ ratio: 1 });
}

test("@phone the released form stays while tasks of synths are off", async ({
  page,
}) => {
  await open(page, { ready: false });
  await expect(page.getByLabel(/^What should/)).toBeVisible();
  await expect(page.getByTestId("task-form")).toHaveCount(0);
});

test("@phone the keyboard fills in the form and sends it once", async ({
  page,
}) => {
  const { form, sent } = await open(page);
  await expect(form.getByRole("heading").first()).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.type("Count the shelves and say what is missing.");
  const who = form.getByRole("combobox").first();
  await who.focus();
  await who.selectOption({ label: "Nova · Shared" });
  await form.getByRole("switch", { name: "Open to everyone" }).focus();
  await page.keyboard.press("Space");
  await form.getByRole("radio", { name: "Repeats" }).focus();
  await page.keyboard.press("ArrowLeft");
  await expect(form.getByRole("radio", { name: "Once" })).toBeChecked();
  await page.keyboard.press("ArrowRight");
  await expect(form.getByRole("radio", { name: "Repeats" })).toBeChecked();
  const save = form.getByRole("button", { name: "Schedule", exact: true });
  await save.focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]!.body).toMatchObject({
    instance_id: NOVA,
    objective: "Count the shelves and say what is missing.",
    open_to_everyone: true,
  });
});

test("@phone a missing field comes into view above the buttons", async ({
  page,
}) => {
  const { form } = await open(page);
  await form.getByLabel(/^What should/).fill("Count the shelves.");
  const monday = form.getByRole("button", { name: "Monday" });
  await monday.click();
  await form.getByRole("heading").first().scrollIntoViewIfNeeded();
  await form.getByRole("button", { name: "Schedule", exact: true }).click();
  await expect(monday).toBeFocused();
  const field = (await monday.boundingBox())!;
  const bar = (await form
    .getByRole("button", { name: "Cancel" })
    .locator("..")
    .boundingBox())!;
  expect(field.y + field.height).toBeLessThanOrEqual(bar.y);
});

for (const zh of [false, true])
  for (const [width, large] of [
    [320, false],
    [360, true],
    [560, false],
    [1120, false],
  ] as const)
    test(`@phone every state fits at ${width} px, large text ${large}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 500, "The other kind of screen");
      await page.setViewportSize({ width, height: width < 768 ? 640 : 800 });
      const { form } = await open(page, { zh });
      if (large)
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
      const who = form.getByRole("combobox").first();
      await form
        .getByRole("button", { name: zh ? "详细设置" : "Details" })
        .click();
      await fits(page);
      for (const synth of [NOVA, VEGA, RIGEL]) {
        await who.selectOption(synth);
        await fits(page);
      }
      await who.selectOption(VEGA);
      const control = form.getByRole("switch");
      await control.click();
      await fits(page);
      const text = (await form
        .getByText(zh ? "对所有人开放" : "Open to everyone", { exact: true })
        .locator("..")
        .boundingBox())!;
      const button = (await control.boundingBox())!;
      // Beside it large words would be broken.
      expect(button.y >= text.y + text.height).toBe(large);
    });

test("@phone at a synth it starts at the edge and its buttons stand at the foot", async ({
  page,
  isMobile,
}) => {
  const { form } = await open(page, {
    address: `/workspace/instances?instance=${NOVA}&tab=work&assignment=new`,
  });
  for (const [width, height] of isMobile
    ? [[360, 640]]
    : [
        [768, 1024],
        [1280, 1100],
      ]) {
    await page.setViewportSize({ width: width!, height: height! });
    const words = (await form.getByRole("textbox").first().boundingBox())!;
    if (isMobile) expect(words).toMatchObject({ x: 16, width: 328 });
    else {
      expect(words.width).toBeLessThanOrEqual(640);
      const cancel = form.getByRole("button", { name: "Cancel" });
      expect((await cancel.boundingBox())!.width).toBeLessThan(200);
    }
    const start = form.getByRole("button", { name: "Start", exact: true });
    const { y, height: tall } = (await start.boundingBox())!;
    expect(Math.abs(height! - y - tall - 12)).toBeLessThanOrEqual(1);
    await fits(page);
  }
});

for (const zh of [false, true])
  for (const [name, address] of [
    [
      "in a synth's tab",
      `/workspace/instances?instance=${NOVA}&tab=work&assignment=new`,
    ],
    ["on the page", undefined],
    ["in a window", `/workspace/chats/${MOCK_THREAD_ID}`],
  ] as const)
    for (const large of [false, true])
      test(`@phone the buttons ${name} never cover what is typed, large text ${large}, Chinese ${zh}`, async ({
        page,
        isMobile,
      }) => {
        test.skip(!isMobile, "There is room");
        await page.setViewportSize({ width: 360, height: 640 });
        const { form } = await open(page, { zh, address });
        if (large)
          await page.addStyleTag({ content: "html{font-size:200%!important}" });
        const foot = form.locator(":scope > div:last-of-type");
        // How far the line that is typed on, the last one, reaches under the buttons.
        const covered = async (field: Locator) => {
          const end = await field.evaluate((area) => {
            const { borderBottomWidth, paddingBottom } = getComputedStyle(area);
            return (
              area.getBoundingClientRect().bottom -
              parseFloat(borderBottomWidth) -
              parseFloat(paddingBottom)
            );
          });
          return end - (await foot.boundingBox())!.y;
        };
        const words = form.getByRole("textbox").first();
        await words.fill("Count one more shelf.\n".repeat(30));
        await words.press("ControlOrMeta+End");
        await page.keyboard.type("Then say what is missing.");
        await expect.poll(() => covered(words)).toBeLessThanOrEqual(0);
        const details = form.getByRole("button", {
          name: zh ? "详细设置" : "Details",
        });
        if ((await details.getAttribute("aria-expanded")) === "false")
          await details.press("Enter");
        else await details.focus();
        await page.keyboard.press("Tab");
        const done = form.getByLabel(/^(How will you know|如何判断)/);
        await expect(done).toBeFocused();
        await expect.poll(() => covered(done)).toBeLessThanOrEqual(0);
        await expect(done).toBeInViewport();
      });

const EDIT = "/workspace/scheduled-tasks?task=shelves&edit=1";
const CHAT = `/workspace/chats/${MOCK_THREAD_ID}`;

for (const zh of [false, true])
  for (const [name, address] of [
    ["changing a synth's task", EDIT],
    ["the window over a conversation", CHAT],
  ] as const)
    test(`@phone ${name} fits, with large text, too, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      await page.setViewportSize(
        isMobile ? { width: 320, height: 640 } : { width: 1120, height: 800 },
      );
      const { form } = await open(page, { zh, address });
      if (address === EDIT)
        await form
          .getByRole("button", { name: zh ? "详细设置" : "Details" })
          .click();
      await fits(page);
      if (isMobile) {
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
        await fits(page);
      }
    });

for (const zh of [false, true])
  test(`@phone no day of the week is wider than another, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    const { form } = await open(page, { zh });
    await form
      .locator("select", { has: page.locator('option[value="weekly"]') })
      .selectOption("weekly");
    const days = form.getByRole("group", {
      name: zh ? "星期" : "On",
      exact: true,
    });
    const rows = async () => {
      const boxes = await days
        .getByRole("button")
        .evaluateAll((all) => all.map((day) => day.getBoundingClientRect()));
      expect(boxes).toHaveLength(7);
      const wide = boxes.map(({ width }) => width);
      expect(Math.max(...wide) - Math.min(...wide)).toBeLessThan(1);
      return new Set(boxes.map(({ top }) => Math.round(top))).size;
    };
    for (const width of isMobile ? [320, 360] : [1120]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await rows()).toBe(1);
      await fits(page);
    }
    if (!isMobile) return;
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    // They may take several rows, but none is stretched over a row of its own.
    expect(await rows()).toBeGreaterThan(1);
    await fits(page);
    expect(
      await days
        .getByRole("button")
        .evaluateAll((all) =>
          all.every((day) => day.scrollWidth <= day.clientWidth),
        ),
    ).toBe(true);
  });

test("@phone a change of a synth's task sends only what is different", async ({
  page,
}) => {
  const { form, sent } = await open(page, { address: EDIT });
  await expect(form.getByRole("heading").first()).toBeFocused();
  await form.getByLabel(/^What should/).fill("Count the boxes.");
  await form.getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(() => sent.length).toBe(1);
  const { operation_id, ...body } = sent[0]!.body;
  expect(operation_id).toBeTruthy();
  expect(body).toEqual({ objective: "Count the boxes.", revision: 4 });
  await expect(form).toHaveCount(0);
});

test("@phone a proposal is given in a window, which asks before it drops anything", async ({
  page,
}) => {
  const { form, sent } = await open(page, { address: CHAT });
  await expect(form.getByRole("heading").first()).toBeFocused();
  const words = form.getByLabel(/^What should/);
  await expect(words).toHaveValue(
    "Review the installation guide. Deadline: Friday afternoon.",
  );
  await expect(form.getByText("guide.md")).toBeAttached();
  await words.fill("Review the guide.");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Keep editing" }).click();
  await expect(words).toHaveValue("Review the guide.");
  await form.getByRole("button", { name: "Start", exact: true }).click();
  await expect(form).toHaveCount(0);
  expect(sent).toHaveLength(1);
  expect(page.url()).toContain(CHAT);
});

test("@phone a proposal that could not be started leads to its page, which says why", async ({
  page,
}) => {
  const { form, sent } = await open(page, { address: CHAT, refused: true });
  await form.getByRole("button", { name: "Start", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`tab=work&work=${workRecord().id}`));
  await expect(
    page.getByText("Nova's files are being changed right now"),
  ).toBeVisible();
  // The window has left no step of its own behind.
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${CHAT}$`));
  await expect(page.getByTestId("assignment-card")).toBeVisible();
  await expect(form).toHaveCount(0);
  expect(sent).toHaveLength(1);
});

test("@phone a copy of a task is a new one with the same words and time", async ({
  page,
}) => {
  const { form } = await open(page, {
    address: "/workspace/scheduled-tasks?task=count",
    form: false,
  });
  const made: Record<string, unknown>[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      request.url().endsWith("/scheduled-tasks")
    )
      made.push(request.postDataJSON() as Record<string, unknown>);
  });
  await page
    .getByTestId("scheduled-task-detail")
    .getByRole("button", { name: "More", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /Make a copy/ })
    .click();
  await expect(form.getByLabel(/^What should/)).toHaveValue(
    "Count the shelves",
  );
  await expect(
    form.getByRole("heading", { name: "New scheduled task" }),
  ).toBeFocused();
  await form.getByRole("button", { name: "Schedule", exact: true }).click();
  await expect.poll(() => made.length).toBe(1);
  expect(made[0]).toMatchObject({
    prompt: "Count the shelves",
    done_when: "Every shelf is counted.",
    schedule_type: "cron",
    schedule_spec: { cron: "0 8 * * 1" },
    timezone: "America/Denver",
  });
});

test("@phone a window that is left unchanged goes back to its button", async ({
  page,
}) => {
  const { form } = await open(page, { address: CHAT });
  await page.keyboard.press("Escape");
  await expect(form).toHaveCount(0);
  await expect(
    page.getByTestId("assignment-card").getByRole("button"),
  ).toBeFocused();
});

for (const zh of [false, true])
  for (const [name, address] of [
    ["09", EDIT],
    ["card", CHAT],
  ] as const)
    test(`@phone pictures of ${name}, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(!PICTURES, "Nobody asked for pictures");
      await page.setViewportSize(
        isMobile ? { width: 360, height: 721 } : { width: 1120, height: 781 },
      );
      await open(page, { zh, address });
      await page.screenshot({
        path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${isMobile ? "phone" : "desk"}.png`,
      });
    });

for (const zh of [false, true])
  test(`@phone pictures of the form, Chinese ${zh}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(!PICTURES, "Nobody asked for pictures");
    await page.setViewportSize(
      isMobile ? { width: 360, height: 721 } : { width: 1120, height: 781 },
    );
    const { form } = await open(page, { zh });
    const shoot = (name: string) =>
      page.screenshot({
        animations: "disabled",
        path: `${PICTURES}/${name}-${zh ? "zh" : "en"}-${isMobile ? "phone" : "desk"}.png`,
      });
    const words = form.getByRole("textbox").first();
    const who = form.getByRole("combobox").first();
    const when = (index: number) =>
      form.getByRole("radio").nth(index).check({ force: true });
    const details = form.locator("button[aria-expanded]:not([aria-haspopup])");
    await shoot("01");
    await details.click();
    await form.locator("fieldset fieldset").last().scrollIntoViewIfNeeded();
    await shoot("06");
    await who.selectOption(NOVA);
    await words.fill(
      "Count the shelves in the store room. Say what is missing, and what has to be ordered this week.",
    );
    await words.scrollIntoViewIfNeeded();
    await shoot("02");
    await form.getByRole("button", { name: /Add a file|添加/ }).focus();
    await shoot("03");
    await details.click();
    await when(1);
    await form.locator("input[type=date]").fill("2026-12-25");
    await form.getByTestId("schedule-preview").scrollIntoViewIfNeeded();
    await shoot("05");
    await when(0);
    await words.scrollIntoViewIfNeeded();
    await shoot("04");
    await who.selectOption(VEGA);
    await shoot("07");
    await form.getByRole("switch").click();
    await shoot("11");
    await who.selectOption(RIGEL);
    await shoot("08");
    await words.fill("");
    await form.locator("button[type=submit]").click();
    await shoot("10");
  });

for (const zh of [false, true])
  test(`@phone a day that has passed is not said to run, Chinese ${zh}`, async ({
    page,
  }) => {
    const { form, sent } = await open(page, { zh });
    await form.getByRole("radio", { name: zh ? "单次" : "Once" }).check();
    const day = form.getByLabel(zh ? "日期" : "Day", { exact: true });
    const box = form.getByTestId("schedule-preview");
    await day.fill("2027-01-04");
    await expect(box).toContainText(zh ? "执行" : "Runs ");
    await day.fill("2026-01-01");
    await expect(box).toBeHidden();
    const past = form.getByText(
      zh ? "该时间已过，请选择更晚的时间。" : /That time has passed/,
    );
    await expect(past).toHaveCount(0);
    await form
      .getByLabel(/^(What should|需要做什么)/)
      .fill("Count the shelves and say what is missing.");
    await form
      .getByRole("button", { name: zh ? "安排" : "Schedule", exact: true })
      .click();
    await expect(past).toBeVisible();
    await expect(box).toBeHidden();
    await fits(page);
    expect(sent).toEqual([]);
    await day.fill("2027-01-04");
    await expect(box).toContainText(zh ? "执行" : "Runs ");
  });
