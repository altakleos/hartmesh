import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

async function visit(page: Page) {
  mockLangGraphAPI(page, {
    threads: Array.from({ length: 20 }, (_, i) => ({
      thread_id: "planning-" + i,
      title: "Planning notes " + i,
      updated_at: new Date(Date.now() - 60000 * i).toISOString(),
      messages: [],
    })),
  });
  await page.goto("/workspace/chats");
  const more = page
    .getByRole("main")
    .getByRole("button", { name: "More for Planning notes 0", exact: true });
  await expect(more).toBeVisible();
  return more;
}

test("the first chat options press opens the dialog and adds history on a slow link @workspace-smoke", async ({
  page,
  hasTouch,
  browserName,
}) => {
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
  if (browserName === "chromium") {
    const session = await page.context().newCDPSession(page);
    await session.send("Network.enable");
    await session.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 150,
      downloadThroughput: 200000,
      uploadThroughput: 200000,
    });
  } else {
    await page.route("**/_next/static/chunks/**", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 150));
      await route.continue();
    });
  }
  await page.evaluate(() => {
    const current = history.length;
    document.addEventListener(
      "pointerdown",
      () => {
        const start = performance.now();
        const observer = new MutationObserver(() => {
          if (
            document.querySelector('[role="dialog"]') &&
            history.length > current
          ) {
            observer.disconnect();
            document.documentElement.dataset.openedAfter = String(
              performance.now() - start,
            );
          }
        });
        observer.observe(document.body, { subtree: true, childList: true });
      },
      { once: true, capture: true },
    );
  });
  if (hasTouch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  await expect(
    page.getByRole("dialog", { name: "Planning notes 0" }),
  ).toBeVisible();
  const root = page.locator("html");
  await expect(root).toHaveAttribute("data-opened-after", /.+/);
  expect(Number(await root.getAttribute("data-opened-after"))).toBeLessThan(
    150,
  );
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
      if (
        refuse &&
        text.includes("ChatListOptions") &&
        text.includes("renameChatTitle") &&
        text.includes("deleteChatAction")
      ) {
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
    await expect(more).toBeFocused();
    await expect(
      page.getByRole("searchbox", { name: "Search chats" }),
    ).toHaveValue("Meeting");
    expect(await viewport.evaluate((el) => el.scrollTop)).toBe(before);
    refuse = false;
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("dialog", { name: "Meeting notes 17" }),
    ).toBeVisible();
  });
}
