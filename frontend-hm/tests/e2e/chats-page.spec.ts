import { expect, test, type Locator, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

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

async function settledTop(viewport: Locator) {
  return viewport.evaluate(async (area) => {
    let top = area.scrollTop,
      still = 0;
    for (let n = 0; n < 180; n++) {
      await new Promise(requestAnimationFrame);
      if (area.scrollTop === top) still++;
      else {
        still = 0;
        top = area.scrollTop;
      }
      if (still >= 15) return top;
    }
    throw new Error("Chat list kept scrolling");
  });
}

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
      await pressControl(
        page,
        main.getByRole("button", { name: "More for " + first }),
      );
      const sheet = page.getByRole("dialog");
      await pressControl(
        page,
        sheet.getByRole("button", { name: deleting ? "Delete…" : "Rename" }),
      );
      if (!deleting) await sheet.getByRole("textbox").fill(second);
      const sent = page.waitForRequest(
        (request) =>
          request.method() === (deleting ? "DELETE" : "PATCH") &&
          request.url().endsWith("/threads/planning"),
      );
      const confirm = sheet.getByRole("button", {
        name: deleting ? "Delete" : "Save",
        exact: true,
      });
      await expect(confirm).toBeEnabled();
      await pressControl(page, confirm);
      await sent;
      try {
        const pending = sheet.getByRole("button", {
          name: deleting ? "Deleting…" : "Saving…",
        });
        await expect(pending).toBeDisabled();
        await expect(sheet.getByRole("heading")).toBeFocused();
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
  for (const index of [290, 2, 37]) {
    const searching = index !== 290;
    test(`Back restores ${searching ? "search results" : "a deep scroll position"} and focus on row ${index}`, async ({
      page,
    }) => {
      mockLangGraphAPI(page, { threads: rows });
      await page.route("**/api/search", (route) =>
        route.fulfill({
          json: {
            items: rows
              .slice(
                route.request().postDataJSON().cursor ? 20 : 0,
                route.request().postDataJSON().cursor ? 40 : 20,
              )
              .map((row) => ({ ...row, type: "thread", agent_name: null })),
            cursor: route.request().postDataJSON().cursor ? null : "more",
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
        if (index > 20) {
          const more = main.getByRole("button", { name: "More results" });
          await more.scrollIntoViewIfNeeded();
          await pressControl(page, more);
          await expect(main.locator("[data-chat-list-row]")).toHaveCount(40);
        }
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
      const item = main.locator(`a[href="/workspace/chats/order-${index}"]`);
      await item.scrollIntoViewIfNeeded();
      await expect(item).toBeInViewport();
      const top = await settledTop(viewport);
      await pressControl(page, item);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText([
        rows[index]!.title,
      ]);
      await page.goBack();
      await expect(field).toHaveValue(searching ? "Delivery" : "");
      if (searching)
        await expect(main.locator("[data-chat-list-row]")).toHaveCount(
          index > 20 ? 40 : 20,
        );
      await expect(item).toBeFocused();
      await expect(item).toBeInViewport();
      expect(Math.abs((await settledTop(viewport)) - top)).toBeLessThan(2);
      await expect
        .poll(async () =>
          Math.abs((await viewport.evaluate((e) => e.scrollTop)) - top),
        )
        .toBeLessThan(2);
    });
  }
  test("Back restores wrapped search rows after five pages", async ({
    page,
  }) => {
    const wrapped = rows.slice(0, 100).map((row) => ({
      ...row,
      title:
        row.title + " followed by a collection and an installation".repeat(3),
    }));
    mockLangGraphAPI(page, { threads: wrapped });
    await page.route("**/api/search", (route) => {
      const from = Number(route.request().postDataJSON().cursor ?? 0);
      return route.fulfill({
        json: {
          items: wrapped
            .slice(from, from + 20)
            .map((row) => ({ ...row, type: "thread", agent_name: null })),
          cursor: from < 80 ? String(from + 20) : null,
        },
      });
    });
    await page.goto("/workspace/chats");
    const main = page.getByRole("main");
    const viewport = main.locator('[data-slot="scroll-area-viewport"]');
    await expect(
      main.getByText(wrapped[0]!.title, { exact: true }),
    ).toBeVisible();
    await main.getByRole("searchbox").fill("Delivery");
    await expect(main.locator("[data-chat-list-row]")).toHaveCount(20);
    const more = main.getByRole("button", { name: "More results" });
    for (let i = 0; i < 4; i++) {
      await expect(more).toBeEnabled();
      await expect
        .poll(async () => {
          await viewport.evaluate((e) => {
            e.scrollTop = e.scrollHeight;
          });
          await settledTop(viewport);
          return more.evaluate((button) => {
            const r = button.getBoundingClientRect();
            return button.contains(
              document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2),
            );
          });
        })
        .toBe(true);
      const response = page.waitForResponse((res) =>
        res.url().endsWith("/api/search"),
      );
      await pressControl(page, more);
      await response;
    }
    await expect(more).toHaveCount(0);
    await viewport.evaluate((e) => {
      e.scrollTop = e.scrollHeight - 1750;
    });
    const top = await settledTop(viewport);
    const target = await main
      .locator("[data-chat-row-link]")
      .evaluateAll((links) =>
        links
          .find((link) => {
            const box = link.getBoundingClientRect();
            return box.top > 120 && box.bottom < innerHeight - 10;
          })
          ?.getAttribute("href"),
      );
    expect(target).toBeTruthy();
    const opened = main.locator('a[href="' + target + '"]');
    await pressControl(page, opened);
    await expect(page).toHaveURL(/chats\/order-/);
    await page.goBack();
    await expect(opened).toBeFocused();
    expect(Math.abs((await settledTop(viewport)) - top)).toBeLessThan(2);
    await expect(opened).toBeInViewport();
    await expect(opened).toBeFocused();
  });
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
  test("a reply with a Markdown title leaves the conversation as the only main heading", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        {
          ...thread("planning", first),
          messages: [
            { type: "human", id: "q", content: "What changed?" },
            {
              type: "ai",
              id: "a",
              additional_kwargs: { reasoning_content: "# Checking totals" },
              content: "# Quarterly summary\n\nShipments increased.",
            },
          ],
        },
      ],
    });
    await page.goto("/workspace/chats/planning");
    await expect(
      page.getByText("Quarterly summary", { exact: true }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([first]);
    await expect(
      page.getByRole("heading", { level: 2, name: "Quarterly summary" }),
    ).toBeVisible();
    await pressControl(
      page,
      page.getByRole("button", { name: "Reasoning", exact: true }),
    );
    await expect(
      page.getByText("Checking totals", { exact: true }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([first]);
    await expect(
      page.getByRole("heading", { level: 2, name: "Checking totals" }),
    ).toBeVisible();
  });

  test("a failed task recheck warns even after an empty list", async ({
    page,
  }) => {
    mockLangGraphAPI(page, { threads: [thread("planning", first)] });
    const tasks = "**/api/scheduled-tasks";
    await page.route(tasks, (route) => route.fulfill({ json: [] }));
    const initial = page.waitForResponse(tasks);
    await page.goto("/workspace/chats");
    expect((await initial).ok()).toBe(true);
    await page.route(tasks, (route) => route.fulfill({ status: 500 }));
    await pressControl(
      page,
      page.getByRole("main").getByRole("button", { name: "More for " + first }),
    );
    const sheet = page.getByRole("dialog");
    await pressControl(page, sheet.getByRole("button", { name: "Delete…" }));
    await expect(sheet.getByRole("alert")).toHaveText(
      "Scheduled tasks could not be checked. Close this question and try again.",
    );
    await expect(
      sheet.getByRole("button", { name: "Delete", exact: true }),
    ).toBeEnabled();
  });

  test("both delete questions describe tasks that use the conversation", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [thread("planning", first), thread("warehouse", second, 5)],
    });
    let unblock!: () => void;
    const held = () =>
      new Promise<void>((resolve) => {
        unblock = resolve;
      });
    let gate = held();
    await page.route("**/api/scheduled-tasks", async (route) => {
      await gate;
      await route.fulfill({
        json: [
          {
            context_mode: "reuse_thread",
            thread_id: "planning",
            status: "active",
          },
        ],
      });
    });
    const releaseTasks = async (sheet: Locator) => {
      const confirm = sheet.getByRole("button", {
        name: "Delete",
        exact: true,
      });
      await expect(confirm).toBeDisabled();
      unblock();
      await expect(confirm).toBeEnabled();
    };
    const warning =
      "A scheduled task answers in this chat. When the chat is deleted, the task cannot run until you edit it and choose where it answers.";
    await page.goto("/workspace/chats");
    for (const title of [first, second]) {
      await page
        .getByRole("main")
        .getByRole("button", { name: "More for " + title })
        .click();
      const sheet = page.getByRole("dialog");
      await sheet.getByRole("button", { name: "Delete…" }).click();
      await expect(sheet.getByText("Delete this chat?")).toBeVisible();
      if (title === first) await releaseTasks(sheet);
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
    gate = held();
    await page.goto("/workspace/chats/planning");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(first);
    await pressControl(
      page,
      page.getByRole("button", { name: "More for this conversation" }),
    );
    await page.getByRole("button", { name: "Delete conversation…" }).click();
    await releaseTasks(page.getByRole("alertdialog"));
    await expect(page.getByRole("alertdialog")).toContainText(warning);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({ status: 500 }),
    );
    await pressControl(
      page,
      page.getByRole("button", { name: "More for this conversation" }),
    );
    await pressControl(
      page,
      page.getByRole("button", { name: "Delete conversation…" }),
    );
    await expect(page.getByRole("alertdialog")).toContainText(
      "Scheduled tasks could not be checked.",
    );
    await expect(page.getByRole("alertdialog")).toContainText(warning);
  });
  test("a refused rename returns focus to the name", async ({ page }) => {
    mockLangGraphAPI(page, { threads: [thread("planning", first)] });
    await page.route("**/threads/planning", (route) =>
      route.request().method() === "PATCH"
        ? route.fulfill({ status: 409, json: {} })
        : route.fallback(),
    );
    await page.goto("/workspace/chats");
    await pressControl(
      page,
      page.getByRole("main").getByRole("button", { name: "More for " + first }),
    );
    const dialog = page.getByRole("dialog");
    await pressControl(page, dialog.getByRole("button", { name: "Rename" }));
    const field = dialog.getByRole("textbox");
    await field.fill(second);
    await pressControl(page, dialog.getByRole("button", { name: "Save" }));
    await expect(dialog.getByRole("alert")).toHaveText(
      "The chat could not be renamed. Try again.",
    );
    await expect(field).toBeFocused();
    await expect(field).toHaveValue(second);
  });
});
