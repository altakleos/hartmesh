import { expect, test, type Page } from "@playwright/test";

import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
  MOCK_THREAD_ID_2,
} from "./utils/mock-api";

const streams = "**/api/langgraph/**/runs/stream";
const next = "Which shelf should we refill first?";
const failure = "No AI model can answer right now.";

/** Records the suggestion requests; the settings wait until released. */
async function serveSuggestions(page: Page) {
  let release!: () => void;
  const settings = new Promise<void>((resolve) => {
    release = resolve;
  });
  const requests: string[] = [];
  await page.route("**/api/suggestions/config", async (route) => {
    await settings;
    await route.fulfill({ json: { enabled: true, max_suggestions: 3 } });
  });
  await page.route("**/api/threads/*/suggestions", (route) => {
    requests.push(new URL(route.request().url()).pathname);
    return route.fulfill({
      json: { suggestions: [next, "When do the parts arrive?"] },
    });
  });
  return { release, requests };
}

/** Keeps the run going until the page shows it, as a real reply does. */
async function holdReply(page: Page) {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(streams, async (route) => {
    await held;
    await route.fallback();
  });
  return async () => {
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toBeVisible();
    // The page reads the conversation again once the run has ended.
    const reloaded = page.waitForResponse("**/messages/page**");
    release();
    return () => reloaded.then((response) => response.finished());
  };
}

async function send(page: Page, text: string) {
  const box = page.locator('textarea[name="message"]');
  await expect(box).toBeEnabled();
  await box.fill(text);
  await box.press("Enter");
}

test("@phone suggestions appear once when their settings load after the reply", async ({
  page,
}, info) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stock count",
        messages: [
          { type: "human", id: "q0", content: "Start the count." },
          { type: "ai", id: "a0", content: "The count is ready." },
        ],
      },
    ],
  });
  const { release, requests } = await serveSuggestions(page);
  const finish = await holdReply(page);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("The count is ready.")).toBeVisible();
  await send(page, "Which shelves need stock?");
  const reloaded = await finish();
  await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
  expect(requests).toEqual([]);
  await page.evaluate((name) => {
    let shown = false;
    const seen = () =>
      [...document.querySelectorAll("button")].some(
        (button) => button.textContent === name,
      );
    new MutationObserver(() => {
      if (seen() === shown) return;
      shown = !shown;
      document.body.dataset.chipChanges = String(
        Number(document.body.dataset.chipChanges ?? 0) + 1,
      );
    }).observe(document.body, { childList: true, subtree: true });
  }, next);

  release();
  const chip = page.getByRole("button", { name: next });
  await expect(chip).toBeVisible();
  // Let the reload of the finished conversation and the fade-in settle.
  await reloaded();
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((animation) => animation.effect?.getTiming().iterations === 1)
        .map((animation) => animation.finished.catch(() => undefined)),
    ),
  );
  // Asked for once, and never taken away and put back.
  expect(requests).toHaveLength(1);
  await expect(page.locator("body")).toHaveAttribute("data-chip-changes", "1");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath("suggestions.png") });

  await chip.click();
  await expect(chip).toBeHidden();
});

for (const kind of ["interrupted", "failed"] as const) {
  test(`@phone an ${kind === "failed" ? "answer that failed" : "interrupted reply"} gets no suggestions`, async ({
    page,
  }, info) => {
    const saved: Record<string, unknown>[] = [
      { type: "human", id: "q0", content: "Start the count." },
      { type: "ai", id: "a0", content: "The count is ready." },
    ];
    mockLangGraphAPI(page, {
      threads: [
        { thread_id: MOCK_THREAD_ID, title: "Stock count", messages: saved },
      ],
    });
    const { release, requests } = await serveSuggestions(page);
    release();
    let streamed = false;
    await page.route(streams, (route) => {
      streamed = true;
      const asked = {
        type: "human",
        id: "q1",
        content: "Which shelves need stock?",
      };
      const reply = {
        type: "ai",
        id: "partial",
        content: "Shelf A12 needs",
        additional_kwargs:
          kind === "failed"
            ? { error_type: "model_failure" }
            : { turn_outcome: "interrupted" },
      };
      const before = [...saved];
      saved.push(
        { ...asked, run_id: MOCK_RUN_ID },
        { ...reply, run_id: MOCK_RUN_ID },
      );
      return handleRunStream(route, {}, [...before, asked], {
        responseMessage: reply,
      });
    });
    const finish = await holdReply(page);
    const configured = page.waitForResponse("**/api/suggestions/config");
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await configured;
    await expect(page.getByText("The count is ready.")).toBeVisible();
    await send(page, "Which shelves need stock?");
    const reloaded = await finish();
    await expect.poll(() => streamed).toBe(true);
    await expect(
      kind === "failed"
        ? page.getByText(failure).last()
        : page.getByText("Shelf A12 needs"),
    ).toBeVisible();
    // The composer offers to send again once the turn has ended.
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toHaveCount(0);
    await expect(page.locator('textarea[name="message"]')).toBeEnabled();
    await reloaded();
    expect(requests).toEqual([]);
    await expect(page.getByRole("button", { name: next })).toHaveCount(0);
    await page.screenshot({ path: info.outputPath(`${kind}.png`) });
  });
}

test("suggestions stay with their own conversation", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stock count",
        messages: [
          { type: "human", id: "q1", content: "Start the count." },
          { type: "ai", id: "a1", content: "The count is ready." },
        ],
      },
      {
        thread_id: MOCK_THREAD_ID_2,
        title: "Supplier list",
        messages: [
          { type: "human", id: "q2", content: "List the suppliers." },
          { type: "ai", id: "a2", content: "Here are the suppliers." },
        ],
      },
    ],
  });
  const { release, requests } = await serveSuggestions(page);
  release();
  const finish = await holdReply(page);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("The count is ready.")).toBeVisible();
  await send(page, "Which shelves need stock?");
  await finish();
  await expect(page.getByRole("button", { name: next })).toBeVisible();

  await page.getByRole("link", { name: "Supplier list" }).first().click();
  await expect(page.getByText("Here are the suppliers.")).toBeVisible();
  await expect(page.getByRole("button", { name: next })).toHaveCount(0);
  expect(requests).toHaveLength(1);
});
