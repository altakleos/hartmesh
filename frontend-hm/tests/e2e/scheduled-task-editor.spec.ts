import { expect, test, type Locator, type Page } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const list = "/workspace/scheduled-tasks";
async function key(page: Page, target: Locator) {
  await expect(target).toBeVisible();
  await target.evaluate((el) => {
    if (!(el instanceof HTMLElement)) throw new Error("Missing control");
    el.focus({ preventScroll: true });
  });
  await expect(target).toBeFocused();
  await page.keyboard.press("Enter");
}
async function open(page: Page) {
  mockLangGraphAPI(page, { threads: [], scheduledTasks: [] });
  await page.route("**/api/threads/search", (route) =>
    route.fulfill({
      json: [
        {
          thread_id: MOCK_THREAD_ID,
          owner_user_id: "default",
          values: { title: "Service report" },
        },
        {
          thread_id: "other",
          owner_user_id: "someone",
          values: { title: "Private report" },
        },
        {
          thread_id: "agent",
          owner_user_id: "default",
          values: { title: "Research report" },
          agent_instance: { id: "one" },
        },
      ],
    }),
  );
  await page.goto(list);
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await key(page, button("New task").first());
  const form = page.getByTestId("scheduled-task-create-form");
  await expect(form.getByRole("heading", { name: "New task" })).toBeFocused();
  const name = form.getByLabel("Name", { exact: true });
  const prompt = form.getByLabel(/^What should /);
  return { button, name, prompt, form };
}
test("choose a zone and own conversation before saving, then go back to the list @phone", async ({
  page,
}) => {
  const { button, name, prompt, form } = await open(page);
  const sent: unknown[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/api/scheduled-tasks") && r.method() === "POST")
      sent.push(r.postDataJSON());
  });
  await key(page, button("Schedule"));
  await expect(name).toBeFocused();
  await expect(form.getByText("Give the task a name.")).toBeVisible();
  await expect(form.getByText("Say what it should do.")).toBeVisible();
  await name.fill("Weekly totals");
  await prompt.fill("Review totals.");
  await expect(form.locator("[aria-invalid=true]")).toHaveCount(0);
  await key(page, button("Change the time zone"));
  const search = page.getByRole("searchbox");
  await expect(search).toBeFocused();
  await search.fill("not a place");
  await expect(page.getByText(/No city matches/)).toBeVisible();
  await search.fill("den");
  await key(page, button("Denver"));
  await expect(form.getByText("Times are in Denver time.")).toBeVisible();
  await form
    .getByRole("radio", { name: "The same conversation every time" })
    .check();
  await key(page, button("Schedule"));
  await expect(button("Choose a conversation")).toBeFocused();
  expect(sent).toHaveLength(0);
  await key(page, button("Choose a conversation"));
  await expect(search).toBeFocused();
  await search.fill("report");
  await expect(page.getByText(/Private report|Research report/)).toHaveCount(0);
  await key(page, button("Service report"));
  await expect(form.getByText("Service report")).toBeVisible();
  await key(page, button("Schedule"));
  await expect(
    page.getByRole("heading", { name: "Weekly totals" }),
  ).toBeVisible();
  expect(sent).toEqual([
    {
      title: "Weekly totals",
      prompt: "Review totals.",
      context_mode: "reuse_thread",
      thread_id: MOCK_THREAD_ID,
      schedule_type: "cron",
      schedule_spec: { cron: "0 8 * * *" },
      timezone: "America/Denver",
    },
  ]);
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(list + "$"));
  await expect(form).toHaveCount(0);
});
test("a changed task asks before leaving by Cancel, browser Back or the bar @phone", async ({
  page,
}) => {
  const { name, button } = await open(page);
  await name.fill("Draft");
  for (const way of ["Cancel", "browser", "Scheduled tasks"]) {
    if (way === "browser") await page.goBack();
    else await key(page, button(way));
    await expect(button("Keep editing")).toBeFocused();
    await key(page, button("Keep editing"));
    await expect(name).toHaveValue("Draft");
  }
  await key(page, button("Cancel"));
  await key(page, button("Leave"));
  await expect(page).toHaveURL(new RegExp(list + "$"));
  await expect(name).toHaveCount(0);
});

test("menu navigation asks before discarding a task draft @phone", async ({
  page,
}) => {
  const { name, button } = await open(page);
  await name.fill("Draft");
  for (const decision of ["Keep editing", "Leave"]) {
    const link = page
      .locator("#workspace-menu")
      .getByRole("link", { name: "New chat", exact: true });
    if (!(await link.isVisible())) await key(page, button("Open the menu"));
    await key(page, link);
    await expect(button("Keep editing")).toBeFocused();
    await key(page, button(decision));
    if (decision === "Keep editing") await expect(name).toHaveValue("Draft");
  }
  await expect(name).toHaveCount(0);
  await expect(page).toHaveURL(/workspace\/chats\/new/);
});

test("missing or refused schedules keep focus at the first field to fix @phone", async ({
  page,
}) => {
  const { form, name, prompt, button } = await open(page);
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/api/scheduled-tasks") && r.method() === "POST")
      sent.push(r.url());
  });
  await page.route("**/api/scheduled-tasks/preview-cron", (route) =>
    route.fulfill({
      status: 422,
      json: { detail: { code: "invalid_schedule", message: "server text" } },
    }),
  );
  await name.fill("Orders");
  await prompt.fill("List orders.");
  const frequency = form.getByRole("combobox", { name: "How often" });
  await frequency.selectOption("weekly");
  await key(page, form.getByRole("button", { pressed: true }));
  await key(page, button("Schedule"));
  await expect(button("Monday")).toBeFocused();
  await expect(form.getByText("Choose at least one day.")).toBeVisible();
  await key(page, button("Monday"));
  await expect(form.getByText("Choose at least one day.")).toHaveCount(0);
  const repeats = form.getByRole("radio", { name: "Repeats" });
  await repeats.evaluate((el) =>
    (el as HTMLElement).focus({ preventScroll: true }),
  );
  await page.keyboard.press("ArrowRight");
  await expect(form.getByRole("radio", { name: "Once" })).toBeChecked();
  await key(page, button("Schedule"));
  const day = form.getByLabel("Day", { exact: true });
  await expect(day).toBeFocused();
  await expect(form.getByText("Choose the day.")).toBeVisible();
  await day.fill("2001-01-01");
  await key(page, button("Schedule"));
  await expect(day).toBeFocused();
  await expect(
    form.getByText("That time has passed. Choose a later one."),
  ).toBeVisible();
  await day.fill("2099-01-01");
  await expect(
    form.getByText("That time has passed. Choose a later one."),
  ).toHaveCount(0);
  await form
    .getByRole("radio", { name: "Once" })
    .evaluate((el) => (el as HTMLElement).focus({ preventScroll: true }));
  await page.keyboard.press("ArrowLeft");
  await frequency.selectOption("custom");
  const cron = form.getByLabel("Cron expression");
  await key(page, button("Schedule"));
  await expect(cron).toBeFocused();
  await expect(form.getByText(/^Write the schedule/)).toBeVisible();
  await cron.fill("invalid");
  await key(page, button("Schedule"));
  await expect(form.getByText(/^This is not a schedule/)).toBeVisible();
  await expect(cron).toBeFocused();
  await expect(form.getByText(/server text/)).toHaveCount(0);
  expect(sent).toEqual([]);
});

for (const choose of [true, false]) {
  test(`schedule editor leaves after ${choose ? "choosing a zone" : "searching without a choice"} @phone`, async ({
    page,
  }) => {
    const { form, button } = await open(page);
    await button("Change the time zone").click();
    await page.getByLabel("Find a city").fill("den");
    if (choose) {
      await button("Denver").click();
      await expect(form.getByText("Times are in Denver time.")).toBeVisible();
    } else await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await button("Cancel").click();
    if (choose) await button("Leave").click();
    await expect(page).toHaveURL(new RegExp(list + "$"));
    await expect(form).toHaveCount(0);
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
}

test.describe("schedule editor city aliases", () => {
  test.use({ timezoneId: "Asia/Kolkata" });
  test("schedule editor finds a city under both names @phone", async ({
    page,
  }) => {
    const { form, button } = await open(page);
    await expect(form.getByTestId("schedule-timezone")).toHaveText(
      "Times are in Kolkata time.",
    );
    await button("Change the time zone").click();
    const sheet = page.getByRole("dialog");
    for (const [current, old] of [
      ["Kolkata", "Calcutta"],
      ["Kyiv", "Kiev"],
      ["Ho Chi Minh", "Saigon"],
      ["Kathmandu", "Katmandu"],
      ["Yangon", "Rangoon"],
    ] as const) {
      for (const query of [current, old]) {
        await sheet.getByLabel("Find a city").fill(query);
        await expect(
          sheet.getByRole("button", { name: new RegExp("^" + current) }),
        ).toBeVisible();
        await expect(
          sheet.getByRole("button", { name: new RegExp("^" + old) }),
        ).toHaveCount(0);
      }
    }
  });
});

test("schedule editor returns focus to the status after Resume @phone", async ({
  page,
}) => {
  const created = "2026-11-16T12:00:00Z";
  // Before the next run below, which the page says only while it is to come.
  await page.clock.setFixedTime(new Date("2026-12-24T16:00:00Z"));
  mockLangGraphAPI(page, {
    threads: [],
    scheduledTasks: [
      {
        id: "paused",
        title: "Review deliveries",
        prompt: "List deliveries due this week.",
        thread_id: null,
        context_mode: "fresh_thread_per_run",
        timezone: "America/Chicago",
        schedule_type: "cron",
        schedule_spec: { cron: "0 7 * * *" },
        status: "paused",
        run_count: 0,
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        next_run_at: "2027-02-02T13:00:00Z",
        created_at: created,
        updated_at: created,
      },
    ],
  });
  await page.goto(list + "?task=paused");
  const task = page.getByTestId("scheduled-task-detail");
  const resume = task.getByRole("button", { name: "Resume", exact: true });
  await expect(resume).toBeInViewport();
  await key(page, resume);
  const status = task.getByRole("status").filter({ hasText: "Runs next" });
  await expect(status).toBeFocused();
  await expect(status).toBeInViewport();
});

test("schedule editor returns from the city sheet to the keyboard opener @workspace-smoke", async ({
  page,
}) => {
  const { button } = await open(page);
  const opener = button("Change the time zone");
  await opener.scrollIntoViewIfNeeded();
  await key(page, opener);
  await page.getByLabel("Find a city").fill("den");
  await key(page, button("Denver"));
  await expect(page.getByTestId("schedule-timezone")).toHaveText(
    "Times are in Denver time.",
  );
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.evaluate(async () => {
    for (let frame = 0; frame < 15; frame++)
      await new Promise(requestAnimationFrame);
  });
  await expect(opener).toBeFocused();
});
