import { expect, test, type Locator, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const first = "Planning notes";
const second = "Warehouse checklist";
const third = "Customer call";
const now = Date.now();
const thread = (id: string, title: string, minutesAgo = 0) => ({
  thread_id: id,
  title,
  updated_at: new Date(now - minutesAgo * 60_000).toISOString(),
  messages: [],
});

async function press(page: Page, target: Locator, touch: boolean) {
  await expect(target).toBeVisible();
  await expect(target).toBeEnabled();
  const point = await target.evaluate(async (element) => {
    let previous = "";
    let still = 0;
    for (let index = 0; index < 120; index += 1) {
      await new Promise(requestAnimationFrame);
      const rect = element.getBoundingClientRect();
      const x = rect.left + rect.width / 2;
      const y = rect.top + rect.height / 2;
      const position = JSON.stringify([x, y, rect.width, rect.height]);
      still = position === previous ? still + 1 : 0;
      previous = position;
      if (still >= 15 && element.contains(document.elementFromPoint(x, y))) {
        return { x, y };
      }
    }
    throw new Error("The control did not settle at a pressable point");
  });
  if (touch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
}

test("Chats opens a separate actions sheet and keeps focus through rename @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      thread("planning", first),
      thread("warehouse", second, 1),
      thread("customer", third, 2),
    ],
  });
  await page.goto("/workspace/chats");
  const main = page.getByRole("main");
  await expect(main).toHaveCount(1);
  await expect(main.getByRole("heading", { name: "Chats" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(["Chats"]);
  const search = main.getByRole("searchbox", { name: "Search chats" });
  await expect(search).toBeVisible();
  await expect(search).not.toBeFocused();
  const row = main.getByRole("link", { name: new RegExp(first) });
  const more = main.getByRole("button", { name: "More for " + first });
  expect((await more.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  if (hasTouch)
    expect((await row.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  await expect(row.getByRole("button")).toHaveCount(0);
  await press(page, more, hasTouch);
  await expect(page).toHaveURL(/\/workspace\/chats$/);
  let menu = page.getByRole("dialog", { name: first });
  await press(
    page,
    menu.getByRole("button", { name: "Rename", exact: true }),
    hasTouch,
  );
  let rename = page.getByRole("dialog", { name: "Rename this chat" });
  const name = rename.getByRole("textbox", { name: "Name" });
  await expect(name).toHaveValue(first);
  await expect(name).toBeFocused();
  await name.fill("");
  await press(
    page,
    rename.getByRole("button", { name: "Save", exact: true }),
    hasTouch,
  );
  await expect(rename.getByText("Give the chat a name.")).toBeVisible();
  await page.goBack();
  await expect(rename).toHaveCount(0);
  await expect(more).toBeFocused();

  for (const close of ["Cancel", "Escape"]) {
    await press(page, more, hasTouch);
    menu = page.getByRole("dialog", { name: first });
    await press(
      page,
      menu.getByRole("button", { name: "Rename", exact: true }),
      hasTouch,
    );
    await name.fill("Unsaved plans");
    if (close === "Cancel") {
      await press(
        page,
        rename.getByRole("button", { name: close, exact: true }),
        hasTouch,
      );
    } else {
      await page.keyboard.press("Escape");
    }
    await expect(rename).toHaveCount(0);
    await expect(row).toBeVisible();
    await expect(more).toBeFocused();
  }

  await press(page, more, hasTouch);
  menu = page.getByRole("dialog", { name: first });
  await press(
    page,
    menu.getByRole("button", { name: "Rename", exact: true }),
    hasTouch,
  );
  rename = page.getByRole("dialog", { name: "Rename this chat" });
  await name.fill("Plans for Tuesday");
  await press(
    page,
    rename.getByRole("button", { name: "Save", exact: true }),
    hasTouch,
  );
  await expect(rename).toHaveCount(0);
  await expect(
    main.getByRole("button", { name: "More for Plans for Tuesday" }),
  ).toBeFocused();
  const renamed = main.getByRole("link", { name: /Plans for Tuesday/ });
  await expect(renamed).toBeVisible();
  await press(page, renamed, hasTouch);
  await expect(page).toHaveURL(/\/workspace\/chats\/planning$/);
});

test("Delete confirms on Cancel, then removes the chat and focuses the next row @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      thread("planning", first),
      thread("warehouse", second, 1),
      thread("customer", third, 2),
    ],
  });
  await page.goto("/workspace/chats");
  const main = page.getByRole("main");
  const more = main.getByRole("button", { name: "More for " + first });
  await press(page, more, hasTouch);
  const menu = page.getByRole("dialog", { name: first });
  await press(
    page,
    menu.getByRole("button", { name: "Delete…", exact: true }),
    hasTouch,
  );
  const question = page.getByRole("dialog", { name: "Delete this chat?" });
  await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
  await press(
    page,
    question.getByRole("button", { name: "Delete", exact: true }),
    hasTouch,
  );
  await expect(question).toHaveCount(0);
  await expect(main.getByRole("link", { name: new RegExp(first) })).toHaveCount(
    0,
  );
  await expect(
    main.getByRole("link", { name: new RegExp(second) }),
  ).toBeFocused();
  await expect(
    page.getByText("Deleted “" + first + "”.", { exact: true }),
  ).toBeVisible();
});

test("Empty Chats invites a new chat @workspace-smoke", async ({ page }) => {
  mockLangGraphAPI(page, { threads: [] });
  await page.goto("/workspace/chats");
  const main = page.getByRole("main");
  await expect(main.getByText("No chats yet.", { exact: true })).toBeVisible();
  await expect(
    main.getByRole("link", { name: "New chat", exact: true }).last(),
  ).toHaveAttribute("href", "/workspace/chats/new");
  await expect(main.getByRole("searchbox")).toHaveCount(0);
});

test("Clearing a search with no matches restores the chat list @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  mockLangGraphAPI(page, { threads: [thread("planning", first)] });
  await page.route("**/api/search", (route) =>
    route.fulfill({ json: { cursor: null, items: [], indexing: false } }),
  );
  await page.goto("/workspace/chats");
  const main = page.getByRole("main");
  const search = main.getByRole("searchbox", { name: "Search chats" });
  await expect(
    main.getByRole("link", { name: /Planning notes/ }),
  ).toBeVisible();
  await search.evaluate((field) => field.focus({ preventScroll: true }));
  await page.keyboard.insertText("Unlisted project");
  await expect(search).toHaveValue("Unlisted project");
  await expect(
    main.getByText("No chat matches “Unlisted project”."),
  ).toBeVisible();
  await press(
    page,
    main.getByRole("button", { name: "Clear the search" }),
    hasTouch,
  );
  await expect(search).toBeFocused();
  await expect(search).toHaveValue("");
  await expect(
    main.getByRole("link", { name: new RegExp(first) }),
  ).toBeVisible();
});

test.describe("Chat list continuity @workspace-smoke", () => {
  for (const deleting of [true, false]) {
    test(`a pending ${deleting ? "deletion" : "rename"} cannot be dismissed`, async ({
      page,
    }) => {
      mockLangGraphAPI(page, { threads: [thread("planning", first)] });
      let resume!: () => void;
      const held = new Promise<void>((resolve) => {
        resume = resolve;
      });
      await page.route("**/threads/planning", async (route) => {
        if (route.request().method() === (deleting ? "DELETE" : "PATCH"))
          await held;
        await route.fallback();
      });
      await page.goto("/workspace/chats");
      const main = page.getByRole("main");
      await main.getByRole("button", { name: "More for " + first }).click();
      const sheet = page.getByRole("dialog");
      await sheet
        .getByRole("button", { name: deleting ? "Delete…" : "Rename" })
        .click();
      if (!deleting) await sheet.getByRole("textbox").fill(second);
      const sent = page.waitForRequest(
        (request) =>
          request.method() === (deleting ? "DELETE" : "PATCH") &&
          request.url().endsWith("/threads/planning"),
      );
      await sheet
        .getByRole("button", {
          name: deleting ? "Delete" : "Save",
          exact: true,
        })
        .click();
      await sent;
      try {
        const pending = sheet.getByRole("button", {
          name: deleting ? "Deleting…" : "Saving…",
        });
        await expect(pending).toBeDisabled();
        await expect(
          sheet.getByRole("button", { name: "Cancel" }),
        ).toBeDisabled();
        await page.keyboard.press("Escape");
        await expect(sheet).toBeVisible();
        await page.goBack();
        await expect(sheet).toBeVisible();
        await page.goBack();
        await expect(sheet).toBeVisible();
        await expect(pending).toBeDisabled();
      } finally {
        resume();
      }
      await expect(sheet).toHaveCount(0);
      if (!deleting)
        await expect(
          main.getByRole("button", { name: "More for " + second }),
        ).toBeFocused();
      await expect(main.getByText(first)).toHaveCount(0);
    });
  }
  const rows = Array.from({ length: 300 }, (_, index) =>
    thread("order-" + index, "Delivery plan " + index, index),
  );
  for (const searching of [false, true]) {
    test(`Back restores ${searching ? "search results" : "a deep scroll position"} and focus`, async ({
      page,
    }) => {
      mockLangGraphAPI(page, { threads: rows });
      await page.route("**/api/search", (route) =>
        route.fulfill({
          json: {
            items: rows
              .slice(0, 20)
              .map((row) => ({ ...row, type: "thread", agent_name: null })),
            cursor: null,
          },
        }),
      );
      await page.goto("/workspace/chats");
      const main = page.getByRole("main");
      const viewport = main.locator('[data-slot="scroll-area-viewport"]');
      const field = main.getByRole("searchbox");
      await expect(
        main.getByText(rows[0]!.title, { exact: true }),
      ).toBeVisible();
      if (searching) {
        await field.fill("Delivery");
        await expect(main.locator("[data-chat-list-row]")).toHaveCount(20);
      } else {
        for (let i = 1; i <= 5; i++) {
          await page
            .getByTestId("chats-page-sentinel")
            .scrollIntoViewIfNeeded();
          await expect
            .poll(() => viewport.evaluate((e) => e.scrollHeight))
            .toBeGreaterThan(2800 * (i + 1));
        }
        await viewport.evaluate((e) => {
          e.scrollTop = 18000;
        });
      }
      const item = main.locator(
        `a[href="/workspace/chats/order-${searching ? 2 : 290}"]`,
      );
      await item.scrollIntoViewIfNeeded();
      await expect(item).toBeInViewport();
      const top = await viewport.evaluate((e) => e.scrollTop);
      await item.click();
      await expect(page.getByRole("heading", { level: 1 })).toHaveText([
        searching ? "Delivery plan 2" : "Delivery plan 290",
      ]);
      await page.goBack();
      await expect(field).toHaveValue(searching ? "Delivery" : "");
      if (searching)
        await expect(main.locator("[data-chat-list-row]")).toHaveCount(20);
      await expect(item).toBeFocused();
      await expect
        .poll(async () =>
          Math.abs((await viewport.evaluate((e) => e.scrollTop)) - top),
        )
        .toBeLessThan(2);
    });
  }
  for (const older of [false, true]) {
    test(`retry the ${older ? "next" : "first"} page after a failed read`, async ({
      page,
    }) => {
      mockLangGraphAPI(page, { threads: rows });
      let failed = true;
      await page.route("**/api/langgraph/threads/search", (route) => {
        if (failed && Boolean(route.request().postDataJSON().offset) === older)
          return route.fulfill({ status: 500, json: {} });
        return route.fallback();
      });
      await page.goto("/workspace/chats");
      const main = page.getByRole("main");
      if (older)
        await page.getByTestId("chats-page-sentinel").scrollIntoViewIfNeeded();
      await expect(main.getByText("Chats could not be loaded.")).toBeVisible({
        timeout: 12000,
      });
      failed = false;
      await main.getByRole("button", { name: "Try again" }).click();
      await expect(
        main.getByText(rows[older ? 50 : 0]!.title, { exact: true }),
      ).toBeVisible();
    });
  }
  test("long search words wrap on the page", async ({ page }) => {
    mockLangGraphAPI(page, { threads: [thread("item", first)] });
    await page.route("**/api/search", (route) =>
      route.fulfill({ json: { items: [], cursor: null } }),
    );
    await page.goto("/workspace/chats");
    const main = page.getByRole("main");
    await expect(main.getByText(first)).toBeVisible();
    await main.getByRole("searchbox").fill("a".repeat(92));
    await expect(main.getByText(/No chat matches/)).toBeVisible();
    expect(
      await main
        .locator('[data-slot="scroll-area-viewport"]')
        .evaluate((e) => e.scrollWidth <= e.clientWidth),
    ).toBe(true);
  });
  test("both delete questions describe tasks that use the conversation", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [thread("planning", first), thread("warehouse", second, 5)],
    });
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({
        json: [
          {
            context_mode: "reuse_thread",
            thread_id: "planning",
            status: "active",
          },
        ],
      }),
    );
    const warning =
      "A scheduled task answers in this chat. When the chat is deleted, the task cannot run until you edit it and choose where it answers.";
    await page.goto("/workspace/chats");
    for (const title of [second, first]) {
      await page
        .getByRole("main")
        .getByRole("button", { name: "More for " + title })
        .click();
      const sheet = page.getByRole("dialog");
      await sheet.getByRole("button", { name: "Delete…" }).click();
      await expect(sheet.getByText("Delete this chat?")).toBeVisible();
      await expect(sheet.getByText(warning)).toHaveCount(
        title === first ? 1 : 0,
      );
      await page.keyboard.press("Escape");
      await expect(sheet).toHaveCount(0);
    }
    await page.route("**/api/langgraph/threads/planning", (route) =>
      route.fulfill({
        json: {
          thread_id: "planning",
          owner_user_id: "default",
          agent_instance: null,
          metadata: {},
          values: { title: first },
          status: "idle",
        },
      }),
    );
    await page.goto("/workspace/chats/planning");
    await page
      .getByRole("button", { name: "More for this conversation" })
      .click();
    await page.getByRole("button", { name: "Delete conversation…" }).click();
    await expect(page.getByRole("alertdialog")).toContainText(warning);
  });
});
