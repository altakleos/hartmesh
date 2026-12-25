import { expect, test, type Page } from "@playwright/test";

import type {
  ScheduledTask,
  ScheduledTaskNotice,
} from "@/core/scheduled-tasks/types";

import {
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  type MockThread,
} from "./utils/mock-api";

test.use({ timezoneId: "UTC" });

const failureTime = "2026-11-20T02:00:00Z";
const today = new Date("2026-11-20T12:00:00Z");

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(today);
});
const rawError =
  "the task did not finish within 15 minutes; execution retirement was unconfirmed at timeout";
const dailyTask: ScheduledTask = {
  id: "task-daily",
  thread_id: MOCK_THREAD_ID,
  context_mode: "reuse_thread",
  title: "Daily summary",
  prompt: "Summarize recent notes.",
  schedule_type: "cron",
  schedule_spec: { cron: "0 2 * * *" },
  timezone: "America/Toronto",
  status: "enabled",
  next_run_at: "2026-11-21T02:00:00Z",
  last_run_at: failureTime,
  last_run_id: "run-daily",
  last_thread_id: MOCK_THREAD_ID,
  last_error: rawError,
  run_count: 1,
  created_at: "2026-11-01T12:00:00Z",
  updated_at: failureTime,
  latest_scheduled_run: {
    status: "failed",
    error: rawError,
    finished_at: failureTime,
  },
};
const otherTask: ScheduledTask = {
  ...dailyTask,
  id: "task-other",
  title: "Weekly checklist",
  last_error: null,
  latest_scheduled_run: null,
};
const failureNotice: ScheduledTaskNotice = {
  id: "bbbbb11111aaaaa22222ccccc33333de",
  task_id: dailyTask.id,
  title: dailyTask.title,
  timezone: dailyTask.timezone,
  failures: 3,
  last_failure_at: failureTime,
};

async function installRoutes(
  page: Page,
  notices: () => ScheduledTaskNotice[],
  acknowledge?: (id: string) => number | void,
  scheduledTasks = [otherTask, dailyTask],
  threads?: MockThread[],
) {
  mockLangGraphAPI(page, {
    scheduledTasks,
    threads,
    features: { firstPage: true },
  });
  await page.route("**/api/scheduled-tasks/notices", (route) =>
    route.fulfill({ json: notices() }),
  );
  await page.route("**/api/scheduled-tasks/*/notice/read", (route) => {
    expect(route.request().method()).toBe("POST");
    const status =
      acknowledge?.(route.request().postDataJSON().notice_id) ?? 204;
    return route.fulfill({ status });
  });
  await page.route("**/api/scheduled-tasks/task-daily/runs?*", (route) =>
    route.fulfill({
      json: [
        {
          id: "failed-run",
          thread_id: MOCK_THREAD_ID,
          run_id: "run-daily",
          scheduled_for: failureTime,
          trigger: "scheduled",
          status: "failed",
          error: rawError,
        },
        {
          id: "queue-timeout",
          thread_id: "unused-thread",
          run_id: null,
          scheduled_for: failureTime,
          trigger: "scheduled",
          status: "failed",
          error: "scheduled task queue wait timeout exceeded",
        },
      ],
    }),
  );
}

const threeNotices = [
  failureNotice,
  {
    ...failureNotice,
    id: "a".repeat(32),
    task_id: otherTask.id,
    title: otherTask.title,
  },
  {
    ...failureNotice,
    id: "c".repeat(32),
    task_id: "task-monthly",
    title: "Monthly schedule",
  },
];

const longNotice = {
  ...failureNotice,
  title: "Monthly inventory and stock count ".repeat(4).slice(0, 130),
};

for (const { from, to } of [
  { from: "/workspace/scheduled-tasks", to: "/workspace/chats/new" },
  { from: "/workspace/attention", to: "/workspace/chats/new" },
  { from: "/workspace/chats", to: "/workspace/chats/new" },
  { from: "/workspace/files", to: "/workspace/chats/new" },
  { from: "/workspace/synths", to: "/workspace/chats/new" },
  { from: "/workspace/chats", to: `/workspace/chats/${MOCK_THREAD_ID}` },
]) {
  test(
    `moves the scheduled notice into the composer from ${from} to ${to}`,
    { tag: "@phone" },
    async ({ page, isMobile, browserName }) => {
      await page.setViewportSize(
        isMobile
          ? browserName === "webkit"
            ? { width: 375, height: 667 }
            : { width: 360, height: 640 }
          : { width: 1280, height: 800 },
      );
      let reads = 0;
      const acknowledged: string[] = [];
      const existingChat = to.endsWith(MOCK_THREAD_ID);
      await installRoutes(
        page,
        () => {
          reads += 1;
          return [failureNotice];
        },
        (id) => {
          acknowledged.push(id);
        },
        undefined,
        existingChat
          ? [{ thread_id: MOCK_THREAD_ID, title: "Delivery questions" }]
          : undefined,
      );

      await page.goto(from);
      const notice = page.getByTestId("scheduled-task-notices");
      const content = page.locator("#workspace-content");
      const inline = content.getByTestId("scheduled-task-notices");
      await expect(notice).toBeVisible();
      await expect(inline).toHaveCount(0);
      await page.evaluate(() => {
        document.body.dataset.noticeNavigation = "same-document";
      });
      const beforeNavigation = reads;

      if (existingChat) {
        await content.getByRole("link", { name: "Delivery questions" }).click();
      } else {
        if (isMobile) {
          await page.getByRole("button", { name: "Open the menu" }).click();
        }
        await page
          .locator("#workspace-menu")
          .getByRole("link", { name: "New chat", exact: true })
          .click();
      }
      await expect(page).toHaveURL(to);
      await expect(
        content.getByRole("textbox", { name: "Message" }),
      ).toBeVisible();
      await expect(inline).toBeVisible({ timeout: 1_000 });
      await expect(notice).toHaveCount(1);
      expect(reads).toBe(beforeNavigation);
      await expect(page.locator("body")).toHaveAttribute(
        "data-notice-navigation",
        "same-document",
      );
      await page.waitForTimeout(2_000);
      await expect(inline).toBeVisible();
      if (to.endsWith("/new")) {
        await page.reload();
        await expect(inline).toBeVisible();
        if (isMobile) {
          await page.getByRole("button", { name: "Open the menu" }).click();
        }
        await page
          .locator("#workspace-menu")
          .getByRole("link", { name: "Files", exact: true })
          .click();
        await expect(page).toHaveURL("/workspace/files");
        await expect(notice).toBeVisible();
        await expect(inline).toHaveCount(0);
      }
      expect(acknowledged).toEqual([]);
    },
  );
}

for (const { width, height, scroll } of [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 667 },
  { width: 1280, height: 800 },
  { width: 320, height: 568, scroll: true },
]) {
  test(
    `keeps the starter cards still as the task notice arrives and goes at ${width}px${scroll ? " after scrolling" : ""}`,
    { tag: "@phone" },
    async ({ page, hasTouch }) => {
      const touch = width < 768;
      test.skip(hasTouch !== touch, "Uses the matching input device");
      await page.setViewportSize({ width, height });
      let notices = [longNotice];
      await installRoutes(
        page,
        () => notices,
        () => {
          notices = [];
        },
      );
      let releaseNotices!: () => void;
      const arrival = new Promise<void>((resolve) => {
        releaseNotices = resolve;
      });
      await page.route("**/api/scheduled-tasks/notices", async (route) => {
        await arrival;
        await route.fallback();
      });
      await page.addInitScript(() => {
        Object.defineProperty(window, "SpeechRecognition", {
          configurable: true,
          value: class SpeechRecognition {},
        });
      });
      await page.route("**/api/v1/auth/preferences", (route) =>
        route.fulfill({ json: { first_reply_completed: false } }),
      );
      await page.goto("/workspace/chats/new");
      // A person with no answer yet is greeted instead of "New chat".
      const heading = page.getByRole("heading", { level: 1 });
      const starters = page
        .getByTestId("new-chat-starters")
        .getByRole("button");
      const composer = page.getByRole("textbox", { name: "Message" });
      const box = composer.locator("xpath=ancestor::form");
      const send = box.getByRole("button", { name: "Send", exact: true });
      const banner = page.getByTestId("scheduled-task-notices");
      await expect(starters).toHaveCount(3);
      const controls = [heading, ...(await starters.all()), box, send];

      const positions = async () => {
        await expect(box).toBeInViewport({ ratio: 1 });
        await expect(send).toBeInViewport({ ratio: 1 });
        return Promise.all(controls.map((control) => control.boundingBox()));
      };
      const compare = (
        before: Awaited<ReturnType<typeof positions>>,
        after: Awaited<ReturnType<typeof positions>>,
        action: string,
      ) => {
        for (const [index, rect] of before.entries()) {
          const later = after[index]!;
          expect
            .soft(
              Math.hypot(later.x - rect!.x, later.y - rect!.y),
              `${action}: position of control ${index}`,
            )
            .toBeLessThanOrEqual(2);
        }
      };

      await expect(heading).toBeVisible();
      await expect(banner).toHaveCount(0);
      // Wait two seconds after New chat is ready before answering its request.
      await page.waitForTimeout(2000);
      const before = await positions();
      releaseNotices();
      const dismiss = banner.getByRole("button", { name: "Dismiss" });
      await expect(dismiss).toBeInViewport({ ratio: 1 });
      const shown = await positions();
      compare(before, shown, "Notice appears");

      if (scroll) {
        const lastCard = page.getByRole("button", { name: /^Type a question/ });
        await expect(lastCard).not.toBeInViewport({ ratio: 1 });
        await lastCard.scrollIntoViewIfNeeded();
        await expect(lastCard).toBeInViewport({ ratio: 1 });
      }
      const beforeClose = scroll ? await positions() : shown;
      const buttonBounds = (await dismiss.boundingBox())!;
      const point = {
        x: buttonBounds.x + buttonBounds.width / 2,
        y: buttonBounds.y + buttonBounds.height / 2,
      };
      if (hasTouch) await page.touchscreen.tap(point.x, point.y);
      else await page.mouse.click(point.x, point.y);
      await expect(banner).toHaveCount(0);
      const closed = await positions();
      compare(beforeClose, closed, "Notice closes");
      const controlAtPoint = await page
        .getByTestId("new-chat-starters")
        .evaluate((list, { x, y }) => {
          const button = document.elementFromPoint(x, y)?.closest("button");
          return Array.from(list.querySelectorAll("button")).findIndex(
            (starter) => starter === button,
          );
        }, point);
      if (controlAtPoint !== -1) {
        const index = controlAtPoint + 1;
        expect
          .soft(
            Math.abs(closed[index]!.y - beforeClose[index]!.y),
            "A starter uncovered at the Dismiss point stays in place",
          )
          .toBeLessThanOrEqual(2);
      }
    },
  );
}

const longDraft = Array.from(
  { length: 15 },
  (_, index) => `Check the stock in aisle ${index + 1}.`,
).join("\n");

for (const { width, height, touch, notices, name, largeNoticeText } of [
  { width: 640, height: 400, touch: false, notices: [], name: "no notice" },
  {
    width: 640,
    height: 400,
    touch: false,
    notices: [failureNotice],
    name: "one notice",
  },
  {
    width: 640,
    height: 400,
    touch: false,
    notices: [longNotice],
    name: "a long task name",
  },
  {
    width: 640,
    height: 400,
    touch: false,
    notices: [
      { ...longNotice, title: "Warehouse safety: " + "WWW ".repeat(28) },
    ],
    name: "a long task name with wide letters",
  },
  {
    width: 640,
    height: 400,
    touch: false,
    notices: [longNotice],
    name: "a long task name in larger type",
    largeNoticeText: true,
  },
  {
    width: 640,
    height: 400,
    touch: false,
    notices: threeNotices,
    name: "three notices",
  },
  {
    width: 320,
    height: 568,
    touch: true,
    notices: [longNotice],
    name: "a long task name",
  },
  {
    width: 360,
    height: 640,
    touch: true,
    notices: threeNotices,
    name: "three notices",
  },
  {
    width: 1280,
    height: 800,
    touch: false,
    notices: threeNotices,
    name: "three notices",
  },
]) {
  test(
    `keeps the New chat composer in view at ${width} by ${height} with ${name}`,
    { tag: "@phone" },
    async ({ page, hasTouch }) => {
      test.skip(
        hasTouch !== touch,
        "Exercises the named viewport's input device",
      );
      await page.setViewportSize({ width, height });
      await installRoutes(page, () => notices);
      await page.addInitScript(() => {
        Object.defineProperty(window, "SpeechRecognition", {
          configurable: true,
          value: class SpeechRecognition {},
        });
      });
      await page.route("**/api/v1/auth/preferences", (route) =>
        route.fulfill({ json: { first_reply_completed: false } }),
      );
      await page.goto("/workspace/chats/new");
      const banner = page.getByTestId("scheduled-task-notices");
      await expect(banner).toHaveCount(notices.length > 0 ? 1 : 0);
      if (largeNoticeText) {
        await page.addStyleTag({
          content:
            '[data-testid="scheduled-task-notices"] [role="status"] { font-size: 1.25rem; line-height: 1.6; }',
        });
      }
      const composer = page.getByRole("textbox", { name: "Message" });
      const box = composer.locator("xpath=ancestor::form");
      const send = box.getByRole("button", { name: "Send", exact: true });
      const starters = page.getByTestId("new-chat-starters");
      await expect(starters).toBeAttached();
      for (const control of [
        box,
        composer,
        box.getByRole("button", { name: "Attach", exact: true }),
        box.getByRole("button", { name: "Speak your message", exact: true }),
        box.getByRole("button", { name: /^Options/ }),
        send,
      ]) {
        await expect(control).toBeInViewport({ ratio: 1 });
      }
      await composer.fill(longDraft);
      await expect(composer).toHaveValue(longDraft);
      await expect(send).toBeEnabled();
      await expect(box).toBeInViewport({ ratio: 1 });
      await expect(send).toBeInViewport({ ratio: 1 });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBe(width);

      const starter = starters.getByRole("button", {
        name: /^Type a question/,
      });
      await starter.scrollIntoViewIfNeeded();
      await expect(starter).toBeInViewport();
      await expect(send).toBeInViewport({ ratio: 1 });
    },
  );
}

for (const path of [
  "/workspace/chats",
  "/workspace/files",
  "/workspace/synths",
  "/workspace/attention",
  "/workspace/scheduled-tasks",
  "/workspace/chats/new",
]) {
  test(
    `keeps the scheduled notice through repeated fresh loads of ${path}`,
    {
      tag: "@phone",
    },
    async ({ page, isMobile, browserName }) => {
      await page.setViewportSize(
        isMobile
          ? browserName === "webkit"
            ? { width: 375, height: 667 }
            : { width: 360, height: 640 }
          : { width: 1280, height: 800 },
      );
      let acknowledgments = 0;
      await installRoutes(
        page,
        () => [failureNotice],
        () => {
          acknowledgments += 1;
        },
      );
      const notice = page.getByTestId("scheduled-task-notices");
      for (let attempt = 1; attempt <= 5; attempt += 1) {
        await test.step(`Fresh load ${attempt}`, async () => {
          await page.goto(path);
          // Check after a real three-second dwell so short-lived notices fail.
          await page.waitForTimeout(3000);
          expect.soft(await notice.isVisible()).toBe(true);
          expect(acknowledgments).toBe(0);
        });
      }
    },
  );
}

for (const viewport of [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
]) {
  for (const [name, notices] of [
    ["three notices", threeNotices],
    ["a long task name", [longNotice]],
  ] as const) {
    test(
      `keeps New chat ready to send with ${name} at ${viewport.width}px`,
      { tag: "@phone" },
      async ({ page, hasTouch }) => {
        test.skip(!hasTouch, "Exercises a phone with touch targets");
        await page.setViewportSize(viewport);
        await installRoutes(page, () => [...notices]);
        await page.route("**/api/v1/auth/preferences", (route) =>
          route.fulfill({ json: { first_reply_completed: false } }),
        );
        await page.goto("/workspace/chats/new");
        const banner = page.getByTestId("scheduled-task-notices");
        await expect(banner.getByRole("status")).toHaveCount(1);
        await expect(banner).toBeInViewport({ ratio: 1 });
        await expect(page.getByTestId("new-chat-starters")).toBeAttached();
        const composer = page.getByRole("textbox", { name: "Message" });
        const send = page.getByRole("button", { name: "Send", exact: true });
        await expect(composer).toBeInViewport({ ratio: 1 });
        await expect(send).toBeInViewport({ ratio: 1 });
        const noticeBounds = (await banner.boundingBox())!;
        expect(noticeBounds.y + noticeBounds.height).toBeLessThan(
          (await composer.boundingBox())!.y,
        );
        await composer.fill("Check the schedule");
        await expect(send).toBeEnabled();
        await expect(send).toBeInViewport({ ratio: 1 });
        await send.tap();
        await expect(
          page.getByText("Hello from DeerFlow!", { exact: true }),
        ).toBeVisible();
      },
    );
  }
}

for (const action of ["Dismiss", "Open Scheduled tasks"]) {
  test(
    `clears the represented tasks once from ${action}`,
    { tag: "@phone" },
    async ({ page }) => {
      let pending = threeNotices.slice(0, 2);
      const acknowledged: string[] = [];
      await installRoutes(
        page,
        () => pending,
        (id) => {
          acknowledged.push(id);
          pending = pending.filter((notice) => notice.id !== id);
        },
        [
          {
            ...otherTask,
            latest_scheduled_run: dailyTask.latest_scheduled_run,
          },
          dailyTask,
        ],
      );
      await page.goto("/workspace/chats/new");
      const banner = page.getByTestId("scheduled-task-notices");
      await expect(banner.getByRole("status")).toHaveText(
        "2 scheduled tasks did not finish.",
      );
      const button = banner.getByRole("button", { name: action });
      await button.focus();
      await expect(button).toBeFocused();
      await button.press("Enter");
      await expect(banner).toHaveCount(0);
      expect(acknowledged.sort()).toEqual(
        threeNotices
          .slice(0, 2)
          .map(({ id }) => id)
          .sort(),
      );
      if (action === "Dismiss") {
        await expect(
          page.getByRole("textbox", { name: "Message" }),
        ).toBeFocused();
      } else {
        await expect(page).toHaveURL(/\/workspace\/scheduled-tasks$/);
        for (const task of [dailyTask, otherTask]) {
          await expect(
            page.getByTestId(`scheduled-task-item-${task.id}`),
          ).toContainText("Did not finish last time");
        }
      }
      await page.reload();
      await expect(banner).toHaveCount(0);
      const unmarked = page.getByRole("link", {
        name: "Scheduled tasks",
        exact: true,
      });
      if (!(await unmarked.isVisible())) {
        await page.locator('[data-sidebar="trigger"]:visible').first().click();
      }
      await expect(unmarked).toBeVisible();
      expect(acknowledged).toHaveLength(2);
    },
  );
}

test(
  "keeps the notice and focus when dismissal is refused",
  { tag: "@phone" },
  async ({ page }) => {
    let refused = 0;
    await installRoutes(
      page,
      () => [failureNotice],
      () => {
        refused += 1;
        return 503;
      },
    );
    await page.goto("/workspace/chats/new");
    const notice = page.getByTestId("scheduled-task-notices");
    const dismiss = notice.getByRole("button", { name: "Dismiss" });
    await dismiss.focus();
    await expect(dismiss).toBeFocused();
    await dismiss.press("Enter");
    await expect.poll(() => refused).toBe(1);
    await expect(notice.getByRole("status")).toContainText("Daily summary");
    await expect(dismiss).toBeFocused();
    await expect(
      page.getByText("The task notice could not be cleared. Try again."),
    ).toBeVisible();
  },
);

for (const colorScheme of ["light", "dark"] as const) {
  for (const viewport of [
    { width: 320, height: 568 },
    { width: 640, height: 400 },
  ]) {
    test(
      `wraps a long notice with both controls in view at ${viewport.width}px in ${colorScheme}`,
      { tag: "@phone" },
      async ({ page }) => {
        await page.setViewportSize(viewport);
        await page.emulateMedia({ colorScheme });
        await installRoutes(page, () => [longNotice]);
        await page.goto("/workspace/chats/new");
        const notice = page.getByTestId("scheduled-task-notices");
        await expect(notice.getByRole("status")).toContainText(
          longNotice.title,
        );
        await expect(
          notice.getByRole("button", { name: "Open the task" }),
        ).toBeInViewport({ ratio: 1 });
        await expect(
          notice.getByRole("button", { name: "Dismiss" }),
        ).toBeInViewport({ ratio: 1 });
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth),
        ).toBe(viewport.width);
      },
    );
  }
}

test(
  "focuses the task name on arrival from a notice",
  { tag: "@phone" },
  async ({ page }) => {
    let pending = [failureNotice];
    await installRoutes(
      page,
      () => pending,
      () => {
        pending = [];
      },
    );
    await page.goto("/workspace/chats/new");
    await page.getByRole("button", { name: "Open the task" }).press("Enter");
    await expect(
      page
        .getByTestId("scheduled-task-detail")
        .getByText(dailyTask.title, { exact: true }),
    ).toBeFocused();
  },
);

test(
  "gives the conversation link in the run history a full-size target",
  { tag: "@workspace-smoke" },
  async ({ page, hasTouch }) => {
    await installRoutes(page, () => []);
    await page.goto("/workspace/scheduled-tasks?task_id=task-daily");
    const link = page
      .getByTestId("scheduled-task-run-list")
      .getByRole("link", { name: /Open the conversation$/ });
    await expect(link).toBeVisible();
    expect((await link.boundingBox())?.height).toBeGreaterThanOrEqual(
      hasTouch ? 44 : 36,
    );
  },
);

test(
  "shows and clears a scheduled failure on the next workspace page",
  { tag: "@phone" },
  async ({ page, browser, baseURL, hasTouch }) => {
    if ((page.viewportSize()?.width ?? 0) > 360)
      await page.setViewportSize({ width: 1280, height: 800 });
    let pending = [failureNotice];
    const acknowledged: string[] = [];
    await installRoutes(
      page,
      () => pending,
      (id) => {
        acknowledged.push(id);
        pending = pending.filter((notice) => notice.id !== id);
      },
    );

    await page.goto("/workspace/chats/new");
    const banner = page.getByTestId("scheduled-task-notices");
    await expect(banner.getByRole("status")).toHaveText(
      "“Daily summary” did not finish 3 times. The last was yesterday at 9:00 PM, Toronto time.",
    );
    const composer = page.getByRole("textbox", { name: "Message" });
    const send = page.getByRole("button", { name: "Send", exact: true });
    await composer.fill("Check the schedule");
    for (const control of [composer, send]) {
      await expect(control).toBeInViewport({ ratio: 1 });
      const bounds = (await control.boundingBox())!;
      expect(bounds.x).toBeGreaterThanOrEqual(0);
      expect(bounds.x + bounds.width).toBeLessThanOrEqual(
        page.viewportSize()!.width,
      );
    }

    const nav = page.getByRole("link", {
      name: "Scheduled tasks: 1 task did not finish",
    });
    const closedSidebar = !(await nav.isVisible());
    if (closedSidebar)
      await page.locator('[data-sidebar="trigger"]:visible').first().click();
    await expect(nav).toBeVisible();
    if (closedSidebar) await page.keyboard.press("Escape");

    const viewTask = banner.getByRole("button", { name: "Open the task" });
    const dismiss = banner.getByRole("button", { name: "Dismiss" });
    if (hasTouch) {
      for (const button of [viewTask, dismiss]) {
        expect((await button.boundingBox())?.height).toBeGreaterThanOrEqual(44);
      }
    }
    await viewTask.focus();
    await page.keyboard.press("Tab");
    await expect(dismiss).toBeFocused();
    await viewTask.press("Enter");

    await expect(page).toHaveURL(/task=task-daily/);
    const detail = page.getByTestId("scheduled-task-detail");
    await expect(
      detail.getByText("Daily summary", { exact: true }),
    ).toBeVisible();
    await expect(banner).toHaveCount(0);
    expect(acknowledged).toEqual([failureNotice.id]);
    const otherContext = await browser.newContext({ baseURL });
    try {
      const other = await otherContext.newPage();
      await installRoutes(other, () => pending);
      await other.goto("/workspace/chats/new");
      await expect(
        other.getByRole("textbox", { name: "Message" }),
      ).toBeVisible();
      await expect(other.getByTestId("scheduled-task-notices")).toHaveCount(0);
    } finally {
      await otherContext.close();
    }
    await expect(
      page.getByTestId("scheduled-task-item-task-daily"),
    ).toContainText("Did not finish last time");
    await expect(
      detail.getByText(/It was still working after/).first(),
    ).toBeVisible();
    const runs = page.getByTestId("scheduled-task-run-list");
    await expect(
      runs.getByRole("link", { name: /Open the conversation$/ }),
    ).toHaveAttribute("href", `/workspace/chats/${MOCK_THREAD_ID}`);
    await expect(
      runs.getByText("It waited too long behind other tasks and was given up."),
    ).toBeVisible();
    await expect(
      runs
        .getByRole("listitem")
        .filter({
          hasText: "It waited too long behind other tasks and was given up.",
        })
        .getByRole("link"),
    ).toHaveCount(0);
  },
);

test(
  "refreshes an open page and only acknowledges a task explicitly opened or dismissed",
  { tag: "@phone" },
  async ({ page }) => {
    await page.clock.install({ time: today });
    let pending: ScheduledTaskNotice[] = [];
    let polls = 0;
    const acknowledged: string[] = [];
    await installRoutes(
      page,
      () => {
        polls += 1;
        return pending;
      },
      (id) => {
        acknowledged.push(id);
        pending = pending.filter((notice) => notice.id !== id);
      },
    );

    await page.goto("/workspace/scheduled-tasks?task_id=task-other");
    const detail = page.getByTestId("scheduled-task-detail");
    await expect(
      detail.getByText("Weekly checklist", { exact: true }),
    ).toBeVisible();
    await expect.poll(() => polls).toBeGreaterThan(0);
    pending = [{ ...failureNotice, failures: 1 }];
    await page.clock.fastForward(15_001);
    const banner = page.getByTestId("scheduled-task-notices");
    await expect(banner.getByRole("status")).toHaveText(
      "“Daily summary” did not finish yesterday at 9:00 PM, Toronto time.",
    );
    const pollsBefore = polls;
    await page.clock.fastForward(61_000);
    await expect.poll(() => polls).toBeGreaterThan(pollsBefore);
    await expect(
      banner.getByRole("button", { name: "Open the task" }),
    ).toBeVisible();
    expect(acknowledged).toEqual([]);
    await banner.getByRole("button", { name: "Dismiss" }).click();
    await expect(banner).toHaveCount(0);
    await expect(page.locator("#workspace-content")).toBeFocused();
    expect(acknowledged).toEqual([failureNotice.id]);
    await expect(
      page.getByTestId("scheduled-task-item-task-daily"),
    ).toContainText("Did not finish last time");

    const pauseNotice: ScheduledTaskNotice = {
      ...failureNotice,
      id: "aaaaa22222bbbbb33333ccccc44444de",
      failures: 0,
      last_failure_at: null,
      pause: { reason: "schedule_invalid", at: failureTime },
    };
    pending = [pauseNotice];
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({
        json: [
          otherTask,
          {
            ...dailyTask,
            status: "paused",
            last_error: "schedule can no longer be computed: unknown time zone",
          },
        ],
      }),
    );
    await page.clock.fastForward(15_001);
    await expect(banner.getByRole("status")).toHaveText(
      "HartMesh paused “Daily summary” yesterday.",
    );
    const task = page.getByTestId("scheduled-task-item-task-daily");
    await expect(task).toContainText("Paused");
    await expect(task).toContainText("Paused by HartMesh");
    const back = page
      .getByRole("main")
      .getByRole("button", { name: "Scheduled tasks", exact: true });
    if (await back.isVisible()) await back.click();
    await task.click();
    await expect(
      detail.getByText(/it can no longer work out when to run it/),
    ).toBeVisible();
    await expect(
      detail.getByText("Daily summary", { exact: true }),
    ).toBeVisible();
    await expect(banner).toHaveCount(0);
    expect(acknowledged).toEqual([failureNotice.id, pauseNotice.id]);
  },
);

const taskDetails = "/workspace/scheduled-tasks?task_id=task-daily";
const workspaceDestinations = [
  taskDetails,
  "/workspace/chats",
  "/workspace/files",
  "/workspace/synths",
  "/workspace/attention",
] as const;

for (const { width, height, touch } of [
  { width: 320, height: 568, touch: true },
  { width: 360, height: 640, touch: true },
  { width: 375, height: 667, touch: true },
  { width: 640, height: 400, touch: false },
  { width: 768, height: 1024, touch: false },
  { width: 1280, height: 800, touch: false },
]) {
  test(
    `a floating scheduled notice leaves the controls reachable at ${width} by ${height}`,
    { tag: "@phone" },
    async ({ page, hasTouch }) => {
      test.skip(
        hasTouch !== touch,
        "Exercises the named viewport's input device",
      );
      test.setTimeout(60_000);
      await page.setViewportSize({ width, height });
      let notices = [longNotice];
      // Keep the notice for a different task so the reviewed one stays open
      // underneath it. The server clears a notice for the task being read.
      await installRoutes(page, () =>
        notices.map((item) =>
          item.task_id === dailyTask.id
            ? { ...item, task_id: "task-inventory" }
            : item,
        ),
      );
      const notice = page.getByTestId("scheduled-task-notices");
      const geometry = expect.configure({ soft: true });
      for (const fixture of [[longNotice], threeNotices]) {
        notices = fixture;
        for (const path of width === 375
          ? [taskDetails]
          : workspaceDestinations) {
          await test.step(`${path} with ${fixture.length} affected tasks`, async () => {
            await page.goto(path);
            await expect
              .poll(() =>
                page.evaluate(async () => {
                  let position: string | undefined;
                  for (let frame = 0; frame < 15; frame++) {
                    await new Promise(requestAnimationFrame);
                    const notices = document.querySelectorAll(
                      '[data-testid="scheduled-task-notices"]',
                    );
                    const current = notices.item(0);
                    if (
                      notices.length !== 1 ||
                      current.getAttribute("data-mounted") !== "true" ||
                      current.getAttribute("data-removed") === "true"
                    ) {
                      return false;
                    }
                    const bounds = current.getBoundingClientRect();
                    const next = [
                      bounds.x,
                      bounds.y,
                      bounds.width,
                      bounds.height,
                    ].join(",");
                    if (position !== undefined && position !== next)
                      return false;
                    position = next;
                  }
                  return true;
                }),
              )
              .toBe(true);
            await expect(notice.getByRole("status")).toBeVisible();
            await expect(notice).toHaveAttribute("data-mounted", "true");
            await expect
              .poll(async () => {
                const box = await notice.boundingBox();
                return box ? Math.round(box.y + box.height) : Infinity;
              })
              .toBeLessThanOrEqual(height);
            if (touch) {
              await geometry
                .poll(
                  async () => {
                    const box = await notice.boundingBox();
                    return (
                      box && [Math.round(box.x), Math.round(box.x + box.width)]
                    );
                  },
                  { timeout: 1200 },
                )
                .toEqual([16, width - 16]);
            }
            if (width === 375) return;
            if (path === taskDetails) {
              await expect(
                page.getByRole("heading", {
                  name: dailyTask.title,
                  exact: true,
                }),
              ).toBeVisible();
            }
            const blocked = await notice.evaluate((toast) => {
              const content =
                document.querySelector<HTMLElement>("#workspace-content")!;
              for (const element of [
                content,
                ...content.querySelectorAll<HTMLElement>("*"),
              ]) {
                if (
                  element.scrollHeight > element.clientHeight &&
                  /^(auto|scroll)$/.test(getComputedStyle(element).overflowY)
                ) {
                  element.scrollTop = element.scrollHeight;
                }
              }
              window.scrollTo(0, document.documentElement.scrollHeight);
              const rect = toast.getBoundingClientRect();
              return [
                ...content.querySelectorAll<HTMLElement>(
                  "a[href], button, input, select, textarea, [role='button'], [role='tab']",
                ),
              ].flatMap((control) => {
                const bounds = control.getBoundingClientRect();
                if (
                  !bounds.width ||
                  !bounds.height ||
                  getComputedStyle(control).visibility !== "visible"
                )
                  return [];
                const x = bounds.x + bounds.width / 2;
                const y = bounds.y + bounds.height / 2;
                if (
                  x < rect.left ||
                  x >= rect.right ||
                  y < rect.top ||
                  y >= rect.bottom
                )
                  return [];
                return [
                  control.getAttribute("aria-label") ??
                    control.textContent?.trim() ??
                    control.tagName,
                ];
              });
            });
            expect
              .soft(
                blocked,
                "The notice must clear the controls at the end of the page",
              )
              .toEqual([]);
          });
        }
      }
    },
  );
}

for (const { width, height } of [
  { width: 1024, height: 768 },
  { width: 1280, height: 800 },
]) {
  test(`the workspace menu stays in view while a task scrolls at ${width}px`, async ({
    page,
    hasTouch,
  }) => {
    test.skip(hasTouch, "Exercises a mouse wheel next to the docked menu");
    await page.setViewportSize({ width, height });
    await installRoutes(page, () => [], undefined, [
      otherTask,
      {
        ...dailyTask,
        prompt:
          "Check the delivery, update the register, and prepare the next day's dispatch note. ".repeat(
            40,
          ),
      },
    ]);
    await page.goto(taskDetails);
    await expect(
      page.getByRole("heading", { name: dailyTask.title, exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Show all of it" }).click();
    const menu = page.locator('[data-slot="sidebar-container"]');
    // Start at the top even when opening the addressed task has focused it.
    await page.evaluate(() => {
      window.scrollTo(0, 0);
      const content =
        document.querySelector<HTMLElement>("#workspace-content")!;
      for (const element of [
        content,
        ...content.querySelectorAll<HTMLElement>("*"),
      ]) {
        if (element.scrollTop > 0) element.scrollTop = 0;
      }
    });
    const bounds = async () => {
      const box = await menu.boundingBox();
      return (
        box && {
          top: Math.round(box.y),
          bottom: Math.round(box.y + box.height),
        }
      );
    };
    await expect.poll(bounds).toEqual({ top: 0, bottom: height });
    await page.mouse.move(width * 0.75, height * 0.75);
    await page.mouse.wheel(0, 2000);
    await expect
      .poll(() =>
        page.evaluate(() => {
          const content =
            document.querySelector<HTMLElement>("#workspace-content")!;
          return Math.max(
            window.scrollY,
            ...[content, ...content.querySelectorAll<HTMLElement>("*")].map(
              (element) => element.scrollTop,
            ),
          );
        }),
      )
      .toBeGreaterThan(0);
    await expect.poll(bounds).toEqual({ top: 0, bottom: height });
    await expect(
      menu.getByRole("link", { name: "New chat", exact: true }),
    ).toBeInViewport({ ratio: 1 });
    await expect(
      menu.getByRole("button", { name: /Settings and more/ }),
    ).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });
}

for (const usingKeyboard of [true, false]) {
  test(
    `opening the task list from a notice focuses the heading with ${usingKeyboard ? "the keyboard" : "a pointer"}`,
    { tag: "@phone" },
    async ({ page, isMobile, browserName, hasTouch }) => {
      await page.setViewportSize(
        isMobile
          ? browserName === "webkit"
            ? { width: 375, height: 667 }
            : { width: 360, height: 640 }
          : { width: 1280, height: 800 },
      );
      let pending = [...threeNotices];
      await installRoutes(
        page,
        () => pending,
        (id) => {
          pending = pending.filter((notice) => notice.id !== id);
        },
      );
      await page.goto("/workspace/chats/new");
      const open = page.getByRole("button", {
        name: "Open Scheduled tasks",
        exact: true,
      });
      if (usingKeyboard) {
        await open.focus();
        await page.keyboard.press("Enter");
      } else if (hasTouch) {
        await open.tap();
      } else {
        await open.click();
      }
      await expect(page).toHaveURL(/\/workspace\/scheduled-tasks$/);
      const heading = page.getByRole("heading", {
        name: "Scheduled tasks",
        exact: true,
      });
      await expect(heading).toBeFocused();
      await expect(heading).toHaveCSS(
        "outline-style",
        usingKeyboard ? "solid" : "none",
      );
      expect(pending).toHaveLength(0);
    },
  );
}

for (const path of ["/workspace/scheduled-tasks", "/workspace/chats/new"]) {
  test(
    `a refused dismissal keeps the notice in view on ${path}`,
    { tag: "@phone" },
    async ({ page, isMobile, browserName }) => {
      await page.setViewportSize(
        isMobile
          ? browserName === "webkit"
            ? { width: 375, height: 667 }
            : { width: 360, height: 640 }
          : { width: 1280, height: 800 },
      );
      await installRoutes(
        page,
        () => [failureNotice],
        () => 500,
      );
      await page.goto(path);
      const notice = page.getByTestId("scheduled-task-notices");
      await expect(notice).toHaveAttribute("data-visible", "true");
      await notice.evaluate((toast) => {
        toast.dataset.hiddenDuringDismiss = "false";
        new MutationObserver((records) => {
          if (
            toast.getAttribute("data-visible") !== "true" ||
            toast.getAttribute("data-removed") === "true" ||
            records.some(
              (record) =>
                record.attributeName === "data-visible" &&
                record.oldValue === "false",
            )
          ) {
            toast.dataset.hiddenDuringDismiss = "true";
          }
        }).observe(toast, {
          attributes: true,
          attributeOldValue: true,
          attributeFilter: ["data-visible", "data-removed"],
        });
      });
      const dismiss = notice.getByRole("button", { name: "Dismiss" });
      await dismiss.focus();
      await dismiss.press("Enter");
      await expect(
        page.getByText("The task notice could not be cleared. Try again.", {
          exact: true,
        }),
      ).toBeVisible();
      await expect(notice).toHaveAttribute(
        "data-hidden-during-dismiss",
        "false",
      );
      await expect(dismiss).toBeFocused();
      await expect(dismiss).toBeInViewport({ ratio: 1 });
    },
  );
}
