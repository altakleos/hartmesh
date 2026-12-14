import { expect, test, type Locator, type Page } from "@playwright/test";

import { draftCard, prepareDrafts } from "./utils/draft-results-fixture";
import { mockLangGraphAPI } from "./utils/mock-api";
import { REPORT_THREAD, reportPane } from "./utils/report-result";

const fileThread = "00000000-0000-0000-0000-000000004271";
const fileTitle = "Team notes and materials";

test.beforeEach(async ({ page }, info) => {
  if (!info.title.endsWith("@phone")) return;
  await page.setViewportSize(
    info.project.name === "iphone"
      ? { width: 375, height: 667 }
      : { width: 360, height: 640 },
  );
});

async function pressEnter(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded();
  await expect(target).toBeInViewport();
  await target.evaluate((button) => button.focus({ preventScroll: true }));
  await expect(target).toBeFocused();
  await page.keyboard.press("Enter");
}

async function arriveFromChats(page: Page, thread: string) {
  await page.goto("/workspace/chats");
  const route = page
    .locator('main a[href="/workspace/chats/' + thread + '"]')
    .first();
  await expect(route).toBeVisible();
  await pressEnter(page, route);
  await expect(page).toHaveURL(new RegExp("/workspace/chats/" + thread + "$"));
}

async function reportConversation(page: Page) {
  await prepareDrafts(page);
  await arriveFromChats(page, REPORT_THREAD);
  const card = draftCard(page, 2);
  await expect(card).toBeAttached();
  return card;
}

async function fileConversation(page: Page, office = false) {
  const filename = office ? "report.xlsx" : "notes.md";
  const path = "/mnt/user-data/outputs/" + filename;
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: fileThread,
        title: fileTitle,
        artifacts: [path],
        messages: [
          { id: "ask", type: "human", content: "Prepare the meeting notes." },
          {
            id: "reply",
            type: "ai",
            content: "The meeting notes are attached.",
            additional_kwargs: { presented_files: [path] },
          },
        ],
      },
    ],
  });
  await page.route(
    "**/api/threads/" + fileThread + "/artifacts" + path,
    (route) =>
      route.fulfill({ contentType: "text/plain", body: "Meeting notes" }),
  );
  await arriveFromChats(page, fileThread);
  return page.getByRole("log").getByRole("button", {
    name: new RegExp("^Open " + filename.replace(".", "\\.") + ","),
  });
}

function conversationAddress(thread = REPORT_THREAD) {
  return new RegExp("/workspace/chats/" + thread + "$");
}

async function stableScroll(card: Locator) {
  return card.evaluate(async (element) => {
    const viewport = element.closest(
      '[aria-label="Conversation"]',
    )?.parentElement;
    if (!viewport) throw new Error("Missing conversation viewport");
    let previous = viewport.scrollTop;
    let frames = 0;
    for (let index = 0; index < 180; index += 1) {
      await new Promise(requestAnimationFrame);
      const current = viewport.scrollTop;
      frames = current === previous ? frames + 1 : 0;
      if (frames >= 15) return current;
      previous = current;
    }
    throw new Error("Conversation scroll did not settle");
  });
}

test("browser Back closes a report at its original card @phone", async ({
  page,
}) => {
  const card = await reportConversation(page);
  await card.scrollIntoViewIfNeeded();
  const before = await stableScroll(card);
  // The card is already in view when the native Enter press opens it.
  await card.evaluate((target) => target.focus({ preventScroll: true }));
  await expect(card).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(reportPane(page)).toBeVisible();
  await expect(page).toHaveURL(conversationAddress());
  await page.goBack();
  await expect(page).toHaveURL(conversationAddress());
  await expect(reportPane(page)).toBeHidden();
  await expect(card).toBeFocused();
  expect(await stableScroll(card)).toBe(before);
  await page.goForward();
  await expect(reportPane(page)).toBeVisible();
  await page.goBack();
  await expect(reportPane(page)).toBeHidden();
  await expect(card).toBeFocused();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});

for (const kind of ["ordinary", "office"]) {
  test(
    "browser Back closes an " + kind + " returned file @phone",
    async ({ page }) => {
      const card = await fileConversation(page, kind === "office");
      await pressEnter(page, card);
      await expect(reportPane(page)).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(conversationAddress(fileThread));
      await expect(reportPane(page)).toBeHidden();
      await expect(card).toBeFocused();
      await page.goBack();
      await expect(page).toHaveURL(/\/workspace\/chats$/);
    },
  );
}

test("opening a file from the conversation menu leaves one Back step @phone", async ({
  page,
}) => {
  const card = await fileConversation(page);
  const before = await stableScroll(card);
  const opener = page.getByRole("button", {
    name: "More for this conversation",
    exact: true,
  });
  await pressEnter(page, opener);
  await pressEnter(
    page,
    page.getByRole("button", { name: /^Files in this conversation/ }),
  );
  const list = page.getByRole("dialog", { name: "Files in this conversation" });
  await pressEnter(page, list.getByRole("button", { name: /^notes\.md/ }));
  await expect(list).toBeHidden();
  await expect(reportPane(page)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(conversationAddress(fileThread));
  await expect(reportPane(page)).toBeHidden();
  await expect(list).toBeHidden();
  await expect(opener).toBeFocused();
  expect(await stableScroll(card)).toBe(before);
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});

for (const method of ["the back control", "Escape"]) {
  test(
    "closing with " + method + " removes the open history step @phone",
    async ({ page }) => {
      const card = await reportConversation(page);
      await pressEnter(page, card);
      await expect(reportPane(page)).toBeVisible();
      if (method === "Escape") await page.keyboard.press("Escape");
      else
        await pressEnter(
          page,
          reportPane(page).getByRole("button", {
            name: "Back to the conversation",
          }),
        );
      await expect(reportPane(page)).toBeHidden();
      await expect(card).toBeFocused();
      await page.goBack();
      await expect(page).toHaveURL(/\/workspace\/chats$/);
      await page.goForward();
      await expect(page).toHaveURL(conversationAddress());
      await expect(card).toBeVisible();
      await expect(reportPane(page)).toBeHidden();
      await page.goForward();
      await expect(page).toHaveURL(conversationAddress());
      await expect(reportPane(page)).toBeHidden();
    },
  );
}

test("switching a report draft replaces the open history step @phone", async ({
  page,
}) => {
  await reportConversation(page);
  const earlier = page.getByRole("button", { name: /^Open draft 1/ });
  await pressEnter(page, earlier);
  const pane = reportPane(page);
  await expect(pane).toBeVisible();
  await pressEnter(page, pane.getByRole("button", { name: "Open draft 2" }));
  await expect(pane.getByRole("button", { name: "Open draft 2" })).toBeHidden();
  await page.goBack();
  await expect(page).toHaveURL(conversationAddress());
  await expect(pane).toBeHidden();
  await expect(earlier).toBeFocused();
});

test("closing a Download sheet leaves the report's Back step @phone", async ({
  page,
}) => {
  const card = await reportConversation(page);
  await pressEnter(page, card);
  const pane = reportPane(page);
  await pressEnter(
    page,
    pane.getByRole("button", { name: "Download", exact: true }),
  );
  const download = page.getByRole("dialog", { name: "Download", exact: true });
  await expect(download).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(download).toBeHidden();
  await expect(pane).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(conversationAddress());
  await expect(pane).toBeHidden();
});

test("reloading keeps a pressed report and only one Back step @phone", async ({
  page,
}) => {
  const card = await reportConversation(page);
  await pressEnter(page, card);
  await expect(reportPane(page)).toBeVisible();
  await page.reload();
  await expect(reportPane(page)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(conversationAddress());
  await expect(reportPane(page)).toBeHidden();
  await expect(card).toBeFocused();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});

test("returning through Chats remembers a report without adding a step @phone", async ({
  page,
}) => {
  const card = await reportConversation(page);
  await pressEnter(page, card);
  await expect(reportPane(page)).toBeVisible();
  await arriveFromChats(page, REPORT_THREAD);
  await expect(reportPane(page)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});

test("a docked file leaves browser Back to the Chats list @workspace-smoke", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const card = await fileConversation(page);
  const count = await page.evaluate(() => history.length);
  await pressEnter(page, card);
  await expect(reportPane(page)).toBeVisible();
  const close = reportPane(page).getByRole("button", {
    name: "Close",
    exact: true,
  });
  await expect(close).toBeInViewport();
  expect(await page.evaluate(() => history.length)).toBe(count);
  await pressEnter(page, close);
  await expect(reportPane(page)).toBeHidden();
  expect(await page.evaluate(() => history.length)).toBe(count);
  await pressEnter(page, card);
  await expect(reportPane(page)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});

test("resizing leaves the open preview's navigation step until close @workspace-smoke", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1279, height: 800 });
  const card = await fileConversation(page);
  const count = await page.evaluate(() => history.length);
  await pressEnter(page, card);
  const preview = reportPane(page);
  await expect(
    page.getByRole("dialog", { name: "File preview" }),
  ).toBeVisible();
  await expect(preview).toBeVisible();
  expect(await page.evaluate(() => history.length)).toBe(count + 1);

  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(page.getByRole("dialog", { name: "File preview" })).toBeHidden();
  await expect(preview).toBeVisible();
  expect(await page.evaluate(() => history.length)).toBe(count + 1);
  await pressEnter(
    page,
    preview.getByRole("button", { name: "Close", exact: true }),
  );
  await expect(preview).toBeHidden();
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/chats$/);
});
