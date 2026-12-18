import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

function isOptions(text: string) {
  return (
    text.includes("ChatOptionsContent") &&
    text.includes("renameChatTitle") &&
    text.includes("deleteChatAction")
  );
}

async function visit(page: Page) {
  mockLangGraphAPI(page, {
    threads: Array.from({ length: 20 }, (_, i) => ({
      thread_id: "planning-" + i,
      title: "Planning notes " + i,
      updated_at: new Date(Date.now() - 60000 * i).toISOString(),
      messages: [],
    })),
  });
  await page.goto("/workspace/chats", { waitUntil: "domcontentloaded" });
  const more = page
    .getByRole("main")
    .getByRole("button", { name: "More for Planning notes 0", exact: true });
  await expect(more).toBeVisible();
  return more;
}

test("the first chat options press opens the dialog and adds history on a slow link @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/_next/static/chunks/*.js*", async (route) => {
    const response = await route.fetch();
    if (isOptions(await response.text())) await held;
    await route.fulfill({ response });
  });
  const more = await visit(page);
  const point = await more.evaluate(async (el) => {
    let frames = 0,
      previous = "";
    const start = performance.now();
    while (performance.now() - start < 4000) {
      await new Promise(requestAnimationFrame);
      const { x, y, width, height } = el.getBoundingClientRect();
      const mid = { x: x + width / 2, y: y + height / 2 };
      const position = JSON.stringify(mid);
      frames = position === previous ? frames + 1 : 0;
      previous = position;
      if (
        frames >= 15 &&
        performance.now() - start >= 250 &&
        el.contains(document.elementFromPoint(mid.x, mid.y))
      )
        return mid;
    }
    throw Error("No stable target");
  });
  // Keep the script in flight even if the page starts it during warm-up.
  await page.evaluate(() => {
    const current = history.length;
    document.addEventListener(
      "click",
      () => {
        // Check the first paint after activation, independent of CI machine speed.
        requestAnimationFrame(() => {
          document.documentElement.dataset.firstPaint = String(
            !!document.querySelector('[role="dialog"]') &&
              history.length === current + 1,
          );
        });
      },
      { once: true, capture: true },
    );
  });
  if (hasTouch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  await expect(
    page.getByRole("dialog", { name: "Planning notes 0" }),
  ).toBeVisible();
  await expect(page.getByRole("dialog").getByRole("status")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute(
    "data-first-paint",
    "true",
  );
  release();
  await expect(
    page
      .getByRole("dialog")
      .getByRole("button", { name: "Rename", exact: true }),
  ).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

for (const failure of ["404", "reset"]) {
  test(`a chat options script failure (${failure}) keeps the list and permits retry @workspace-smoke`, async ({
    page,
  }) => {
    let refuse = true,
      attempts = 0;
    await page.route("**/_next/static/chunks/*.js*", async (route) => {
      const response = await route.fetch();
      const text = await response.text();
      if (refuse && isOptions(text)) {
        attempts++;
        return failure === "reset"
          ? route.abort("connectionreset")
          : route.fulfill({ status: 404, body: "" });
      }
      return route.fulfill({ response });
    });
    await page.route("**/api/search", (route) =>
      route.fulfill({
        json: {
          items: Array.from({ length: 20 }, (_, i) => ({
            thread_id: "result-" + i,
            title: "Meeting notes " + i,
            updated_at: new Date(Date.now() - 60000 * i).toISOString(),
            type: "thread",
            agent_name: null,
          })),
          cursor: null,
        },
      }),
    );
    await visit(page);
    const main = page.getByRole("main");
    const field = main.getByRole("searchbox");
    await field.fill("Meeting");
    const more = main.getByRole("button", {
      name: "More for Meeting notes 17",
      exact: true,
    });
    await expect(more).toBeVisible();
    const viewport = main.locator('[data-slot="scroll-area-viewport"]');
    const before = await viewport.evaluate(async (el) => {
      el.scrollTop = el.scrollHeight;
      let last = -1,
        stable = 0;
      for (let i = 0; i < 120; i++) {
        await new Promise(requestAnimationFrame);
        stable = last === el.scrollTop ? stable + 1 : 0;
        last = el.scrollTop;
        if (stable >= 15) return last;
      }
      throw Error("Search did not settle");
    });
    expect(before).toBeGreaterThan(0);
    await expect(more).toBeInViewport();
    await more.evaluate((el) => el.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    await expect(
      page.getByText("Couldn’t open the chat options. Try again."),
    ).toBeVisible();
    expect(attempts).toBeGreaterThan(0);
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(1);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(more).toBeFocused();
    await expect(
      page.getByRole("searchbox", { name: "Search chats" }),
    ).toHaveValue("Meeting");
    expect(await viewport.evaluate((el) => el.scrollTop)).toBe(before);
    refuse = false;
    await page.keyboard.press("Enter");
    await expect(
      page
        .getByRole("dialog", { name: "Meeting notes 17" })
        .getByRole("button", { name: "Rename", exact: true }),
    ).toBeVisible();
  });
}

test("Back during a chat options download cancels the press @workspace-smoke", async ({
  page,
}) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  let attempts = 0;
  await page.route("**/_next/static/chunks/*.js*", async (route) => {
    const response = await route.fetch();
    if (!isOptions(await response.text())) return route.fulfill({ response });
    attempts++;
    await held;
    return route.fulfill({ status: 404, body: "" });
  });
  const more = await visit(page);
  await more.evaluate((el) => el.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog").getByRole("status")).toBeVisible();
  await page.evaluate(() => history.back());
  await expect(more).toBeFocused();
  const field = page.getByRole("main").getByRole("searchbox");
  await field.evaluate((el) => el.focus({ preventScroll: true }));
  release();
  await expect.poll(() => attempts).toBeGreaterThan(1);
  await expect(field).toBeFocused();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.getByText("Couldn’t open the chat options. Try again."),
  ).toHaveCount(0);
});
