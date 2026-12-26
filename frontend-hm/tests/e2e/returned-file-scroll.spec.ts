import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import type { Message } from "@langchain/langgraph-sdk";
import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import { acceptStreamRequest } from "./utils/run-stream-fixture";

const file = "/mnt/user-data/outputs/delivery-note.md";
const paragraph =
  "The team checks stock levels, delivery dates and loading times before sending the weekly schedule. ".repeat(
    6,
  );

async function openConversation(
  page: Page,
  afterCard = Array(12).fill(paragraph).join("\n\n"),
  liveReply?: { question: string; text: string },
) {
  const messages: Message[] = [
    {
      type: "human",
      id: "request",
      content: "Prepare the delivery note.",
    },
    {
      type: "ai",
      id: "reply",
      content: Array(4).fill(paragraph).join("\n\n"),
      additional_kwargs: { presented_files: [file] },
    },
  ];
  if (afterCard) {
    messages.push(
      { type: "human", id: "follow-up", content: "What else should we check?" },
      { type: "ai", id: "checklist", content: afterCard },
    );
  }
  if (liveReply) {
    messages.push(
      {
        type: "human",
        id: "loading-slot-question",
        content: liveReply.question,
      },
      { type: "ai", id: "loading-slot-reply", content: liveReply.text },
    );
  }
  mockLangGraphAPI(page, {
    features: { runInputs: !!liveReply },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Delivery arrangements",
        messages,
        artifacts: [file],
      },
    ],
  });
  if (liveReply) {
    const activeRun = {
      run_id: MOCK_RUN_ID,
      thread_id: MOCK_THREAD_ID,
      status: "running",
      assistant_id: "lead_agent",
      metadata: {},
      kwargs: {},
      created_at: new Date().toISOString(),
    };
    await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
      route.fulfill({ json: { items: [], active_run_id: MOCK_RUN_ID } }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs`,
      (route) => route.fulfill({ json: [activeRun] }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
      (route) => route.fulfill({ json: activeRun }),
    );
  }

  await page.route(`**/api/threads/${MOCK_THREAD_ID}/artifacts**`, (route) =>
    route.fulfill({
      contentType: "text/markdown",
      body: "The delivery is ready for Thursday.",
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const card = page.getByRole("button", { name: /^Open delivery-note\.md,/ });
  await expect(card).toBeAttached();
  return { card, messages };
}

function measure(card: Locator) {
  return card.evaluate((button) => {
    const region = button.closest('[role="region"][aria-label="Conversation"]');
    const viewport = region?.parentElement;
    if (!viewport) throw new Error("Conversation viewport is missing");
    const rect = button.getBoundingClientRect();
    return {
      x: rect.x + rect.width / 2,
      y: rect.y + rect.height / 2,
      top: rect.top,
      bottom: rect.bottom,
      scrollTop: viewport.scrollTop,
      fromBottom:
        viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop,
      width: viewport.clientWidth,
      viewportTop: viewport.getBoundingClientRect().top,
      viewportHeight: viewport.clientHeight,
    };
  });
}

async function centerCard(page: Page, card: Locator) {
  const initial = await measure(card);
  await page.mouse.move(
    initial.x,
    initial.viewportTop + initial.viewportHeight / 2,
  );
  await page.mouse.wheel(
    0,
    initial.y - initial.viewportTop - initial.viewportHeight / 2,
  );
  await expect
    .poll(async () => {
      const { y, viewportTop, viewportHeight } = await measure(card);
      return Math.abs(y - viewportTop - viewportHeight / 2);
    })
    .toBeLessThan(50);
  const before = await measure(card);
  expect(before.fromBottom).toBeGreaterThanOrEqual(200);
  return before;
}

async function openNewestFileReply(page: Page) {
  const files = [
    file,
    ...Array.from(
      { length: 5 },
      (_, index) => `/mnt/user-data/outputs/stock-sheet-${index + 1}.md`,
    ),
  ];
  const table = [
    "| Stockroom | Available | Reserved | Check date |",
    "| --- | ---: | ---: | --- |",
    ...Array.from(
      { length: 10 },
      (_, index) => `| Row ${index + 1}, lower racks | 12 | 5 | Friday |`,
    ),
  ].join("\n");
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Quarterly stock check",
        artifacts: files,
        messages: [
          {
            type: "human",
            id: "stock-question",
            content: "Prepare the stockroom check sheets.",
          },
          {
            type: "ai",
            id: "stock-step",
            content: "",
            tool_calls: [
              {
                id: "write-stock",
                name: "write_file",
                args: { path: file, content: "Check the loading racks." },
              },
            ],
          },
          {
            type: "tool",
            id: "stock-step-result",
            name: "write_file",
            tool_call_id: "write-stock",
            content: "Saved the file.",
          },
          {
            type: "ai",
            id: "stock-answer",
            content: `The count is ready.\n\n${table}\n\n${paragraph}`,
            tool_calls: [
              {
                id: "present-stock",
                name: "present_files",
                args: { filepaths: files },
              },
            ],
          },
        ],
      },
    ],
  });
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/artifacts**`, (route) =>
    route.fulfill({
      contentType: "text/markdown",
      body: "# Stockroom checks\n\nLeave the loading racks clear.",
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const card = page.getByRole("button", { name: /^Open delivery-note\.md,/ });
  await expect(card).toBeAttached();
  await expect
    .poll(async () => (await measure(card)).fromBottom)
    .toBeLessThanOrEqual(1);
  return card;
}

function waitForScrollToSettle(card: Locator) {
  return expect
    .poll(() =>
      card.evaluate(async (button) => {
        const region = button.closest(
          '[role="region"][aria-label="Conversation"]',
        );
        const viewport = region?.parentElement;
        if (!viewport) throw new Error("Conversation viewport is missing");
        const sampleOnNextFrame = () =>
          new Promise<{ distance: number; time: number }>((resolve) =>
            requestAnimationFrame((time) =>
              resolve({
                distance:
                  viewport.scrollHeight -
                  viewport.clientHeight -
                  viewport.scrollTop,
                time,
              }),
            ),
          );
        const start = await sampleOnNextFrame();
        let elapsed = 0;
        for (let frame = 1; frame < 15 || elapsed < 250; frame += 1) {
          const sample = await sampleOnNextFrame();
          if (sample.distance !== start.distance) return false;
          elapsed = sample.time - start.time;
        }
        return true;
      }),
    )
    .toBe(true);
}

async function scrollBackInNewestReply(page: Page, card: Locator) {
  await waitForScrollToSettle(card);
  const end = await measure(card);
  await page.mouse.move(end.x, end.viewportTop + end.viewportHeight / 2);
  await page.mouse.wheel(0, -250);
  await expect
    .poll(async () => end.scrollTop - (await measure(card)).scrollTop)
    .toBeGreaterThanOrEqual(200);
  await waitForScrollToSettle(card);
  const before = await measure(card);
  const actions = page.getByTestId("latest-reply-actions");
  await expect(actions).toBeAttached();
  const actionsTop = await actions.evaluate(
    (row) => row.getBoundingClientRect().top,
  );
  expect(actionsTop - before.bottom).toBeGreaterThanOrEqual(200);
  expect(end.scrollTop - before.scrollTop).toBeGreaterThanOrEqual(200);
  expect(before.fromBottom).toBeGreaterThanOrEqual(200);
  return before;
}

for (const size of [
  { width: 1280, height: 800 },
  { width: 1920, height: 1080 },
]) {
  for (const activation of ["mouse", "keyboard"] as const) {
    for (const alreadyOpen of [false, true]) {
      test(
        `${alreadyOpen ? "reopening" : "opening"} a file in the latest reply preserves its place at ${size.width} with ${activation}`,
        { tag: "@file-dock" },
        async ({ page }) => {
          await page.setViewportSize(size);
          const card = await openNewestFileReply(page);
          const view = page.getByTestId("returned-file-view");
          const close = view.getByRole("button", {
            name: "Close",
            exact: true,
          });
          if (alreadyOpen) {
            const width = (await measure(card)).width;
            await card.press("Enter");
            await expect(close).toBeFocused();
            await expect
              .poll(async () => width - (await measure(card)).width)
              .toBeGreaterThanOrEqual(439);
          }
          const before = await scrollBackInNewestReply(page, card);
          // Locator clicks can scroll a clipped card into view before pressing it.
          await card.evaluate((button) => {
            button.addEventListener(
              "click",
              () => button.setAttribute("data-file-pressed", "true"),
              { once: true },
            );
          });
          if (activation === "mouse") {
            expect(
              await card.evaluate(
                (button, { x, y }) =>
                  button.contains(document.elementFromPoint(x, y)),
                { x: before.x, y: before.y },
              ),
            ).toBe(true);
            await page.mouse.click(before.x, before.y);
          } else {
            await card.evaluate((button: HTMLElement) =>
              button.focus({ preventScroll: true }),
            );
            await page.keyboard.press("Enter");
            await expect(close).toBeFocused();
          }
          await expect(card).toHaveAttribute("data-file-pressed", "true");
          await expect(view).toBeVisible();
          if (alreadyOpen) {
            await page.evaluate(
              () =>
                new Promise<void>((resolve) => {
                  requestAnimationFrame(() =>
                    requestAnimationFrame(() => resolve()),
                  );
                }),
            );
            expect((await measure(card)).scrollTop).toBe(before.scrollTop);
          } else {
            await expect
              .poll(async () => before.width - (await measure(card)).width)
              .toBeGreaterThanOrEqual(439);
            await expect
              .poll(async () =>
                Math.abs((await measure(card)).top - before.top),
              )
              .toBeLessThanOrEqual(24);
          }
        },
      );
    }
  }
}

for (const size of [
  { width: 1280, height: 800 },
  { width: 1920, height: 1080 },
]) {
  for (const activation of ["mouse", "keyboard"] as const) {
    test(
      `opening a docked file keeps its card in view at ${size.width} with ${activation}`,
      { tag: "@file-dock" },
      async ({ page }) => {
        await page.setViewportSize(size);
        const { card } = await openConversation(page);
        await expect
          .poll(async () => (await measure(card)).fromBottom)
          .toBeLessThanOrEqual(1);
        const before = await centerCard(page, card);
        if (activation === "mouse") {
          await card.evaluate((button) => {
            button.addEventListener(
              "click",
              () => {
                button.toggleAttribute(
                  "data-natively-focused",
                  document.activeElement === button,
                );
              },
              { capture: true, once: true },
            );
          });
          await page.mouse.click(before.x, before.y);
        } else {
          await card.evaluate((button: HTMLElement) =>
            button.focus({ preventScroll: true }),
          );
          await page.keyboard.press("Enter");
        }
        const close = page
          .getByTestId("returned-file-view")
          .getByRole("button", { name: "Close", exact: true });
        await expect(close).toBeVisible();
        if (activation === "keyboard") {
          await expect(close).toBeFocused();
        } else {
          expect(
            await card.evaluate(
              (button) =>
                (document.activeElement === button) ===
                button.hasAttribute("data-natively-focused"),
            ),
          ).toBe(true);
        }
        await expect
          .poll(async () => before.width - (await measure(card)).width)
          .toBeGreaterThanOrEqual(439);
        await expect
          .poll(async () => Math.abs((await measure(card)).top - before.top), {
            message: `Card top before opening: ${before.top}px`,
          })
          .toBeLessThanOrEqual(24);
      },
    );
  }
}

test(
  "opening a docked file keeps the latest reply in view",
  { tag: "@file-dock" },
  async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    const { card } = await openConversation(
      page,
      "Check that the receiving team is available.",
    );
    await expect
      .poll(async () => (await measure(card)).fromBottom)
      .toBeLessThanOrEqual(1);
    const before = await measure(card);
    await page.mouse.click(before.x, before.y);
    await expect(page.getByTestId("returned-file-view")).toBeVisible();
    await expect
      .poll(async () => before.width - (await measure(card)).width)
      .toBeGreaterThanOrEqual(439);
    await expect
      .poll(async () => (await measure(card)).fromBottom)
      .toBeLessThanOrEqual(1);
  },
);

test(
  "pressing the same docked file card keeps the scroll position",
  { tag: "@file-dock" },
  async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    const { card } = await openConversation(
      page,
      "Check that the receiving team is available.",
    );
    await expect
      .poll(async () => (await measure(card)).fromBottom)
      .toBeLessThanOrEqual(1);
    await card.press("Enter");
    const view = page.getByTestId("returned-file-view");
    const close = view.getByRole("button", { name: "Close", exact: true });
    await expect(close).toBeFocused();
    await expect
      .poll(async () => (await measure(card)).fromBottom)
      .toBeLessThanOrEqual(1);
    const end = await measure(card);
    await page.mouse.move(end.x, end.viewportTop + end.viewportHeight / 2);
    const wheelDistance = 220;
    await page.mouse.wheel(0, -wheelDistance);
    await expect
      .poll(async () =>
        Math.abs(
          end.scrollTop - (await measure(card)).scrollTop - wheelDistance,
        ),
      )
      .toBeLessThanOrEqual(1);
    const before = await measure(card);
    expect(before.fromBottom).toBeGreaterThanOrEqual(200);
    expect(before.y).toBeLessThan(before.viewportTop + before.viewportHeight);
    await page.mouse.click(before.x, before.y);
    const afterMouse = await measure(card);
    await card.evaluate((button: HTMLElement) =>
      button.focus({ preventScroll: true }),
    );
    await page.keyboard.press("Enter");
    await expect(close).toBeFocused();
    const afterKeyboard = await measure(card);
    expect(afterMouse.scrollTop).toBe(before.scrollTop);
    expect(afterKeyboard.scrollTop).toBe(before.scrollTop);
    await page.keyboard.press("Escape");
    await expect(card).toBeFocused();
  },
);

test(
  "opening an earlier file keeps the end of a streaming reply in view",
  { tag: "@file-dock" },
  async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 1080 });
    const prompt = "Can you confirm the last loading slot?";
    let stream: ServerResponse | undefined;
    const server = createServer((request, response) => {
      if (!acceptStreamRequest(request, response)) return;
      stream = response;
      response.writeHead(200, {
        "Content-Location": `/api/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
        "Cache-Control": "no-cache",
        "Content-Type": "text/event-stream",
      });
      response.write(`: ${" ".repeat(4096)}\n\n`);
      response.write(
        `event: metadata\ndata: ${JSON.stringify({ run_id: MOCK_RUN_ID, thread_id: MOCK_THREAD_ID })}\n\n`,
      );
    });
    await new Promise<void>((resolve) =>
      server.listen(0, "127.0.0.1", resolve),
    );
    try {
      // Rejoin the stream from another tab. This keeps the fixture independent
      // of the separate behavior that retains a newly sent question in view.
      await page.addInitScript(
        ({ streamURL, path }) => {
          const browserFetch = window.fetch.bind(window);
          window.fetch = (input, options) => {
            const url = new URL(
              input instanceof Request ? input.url : input,
              location.href,
            );
            return url.pathname === path
              ? browserFetch(streamURL, options)
              : browserFetch(input, options);
          };
        },
        {
          streamURL: `http://127.0.0.1:${(server.address() as AddressInfo).port}/stream`,
          path: `/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}/stream`,
        },
      );
      const start = "The last slot is on Thursday.";
      const { card, messages } = await openConversation(page, "", {
        question: prompt,
        text: start,
      });
      await expect.poll(() => Boolean(stream)).toBe(true);
      await expect(
        page.getByRole("button", { name: "Stop current work", exact: true }),
      ).toBeVisible();
      await expect(page.getByText(start, { exact: true })).toBeInViewport();
      await expect
        .poll(async () => (await measure(card)).fromBottom)
        .toBeLessThanOrEqual(2);
      const before = await measure(card);
      expect(before.y).toBeLessThan(before.viewportTop + before.viewportHeight);
      expect(before.y).toBeGreaterThan(before.viewportTop);
      await page.mouse.click(before.x, before.y);
      await expect(page.getByTestId("returned-file-view")).toBeVisible();
      await expect
        .poll(async () => before.width - (await measure(card)).width)
        .toBeGreaterThanOrEqual(439);
      const end = "The receiving team has confirmed the slot.";
      stream!.write(
        `event: values\ndata: ${JSON.stringify({
          artifacts: [file],
          messages: [
            ...messages.slice(0, -1),
            {
              type: "ai",
              id: "loading-slot-reply",
              content: `${start}\n\n${paragraph}\n\n${end}`,
            },
          ],
        })}\n\n`,
      );
      await expect(page.getByText(end, { exact: true })).toBeInViewport();
      await expect
        .poll(async () => (await measure(card)).fromBottom)
        .toBeLessThanOrEqual(2);
      await expect(
        page.getByRole("button", { name: "Stop current work", exact: true }),
      ).toBeVisible();
    } finally {
      stream?.end();
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  },
);
