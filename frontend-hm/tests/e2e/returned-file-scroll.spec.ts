import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import type { Message } from "@langchain/langgraph-sdk";
import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const file = "/mnt/user-data/outputs/delivery-note.md";
const paragraph =
  "The team checks stock levels, delivery dates and loading times before sending the weekly schedule. ".repeat(
    6,
  );

async function openConversation(
  page: Page,
  afterCard = Array(12).fill(paragraph).join("\n\n"),
  beforeCard = Array(4).fill(paragraph).join("\n\n"),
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
      content: beforeCard,
      additional_kwargs: { presented_files: [file] },
    },
  ];
  if (afterCard) {
    messages.push(
      { type: "human", id: "follow-up", content: "What else should we check?" },
      { type: "ai", id: "checklist", content: afterCard },
    );
  }
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Delivery arrangements",
        messages,
        artifacts: [file],
      },
    ],
  });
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
    await page.mouse.wheel(0, -220);
    await expect
      .poll(async () => (await measure(card)).fromBottom)
      .toBeGreaterThanOrEqual(200);
    const before = await measure(card);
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
      await connectRunStream(
        page,
        `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
      );
      const { card, messages } = await openConversation(
        page,
        "",
        Array(12).fill(paragraph).join("\n\n"),
      );
      const composer = page.getByPlaceholder("Type your message");
      await composer.fill(prompt);
      await composer.press("Enter");
      await expect.poll(() => Boolean(stream)).toBe(true);
      const writeReply = (content: string) => {
        stream!.write(
          `event: values\ndata: ${JSON.stringify({
            artifacts: [file],
            messages: [
              ...messages,
              { type: "human", id: "loading-slot-question", content: prompt },
              { type: "ai", id: "loading-slot-reply", content },
            ],
          })}\n\n`,
        );
      };
      const start = "The last slot is on Thursday.";
      await expect(
        page.getByRole("button", { name: "Stop", exact: true }),
      ).toBeVisible();
      writeReply(start);
      await expect(page.getByText(start, { exact: true })).toBeInViewport();
      const initial = await measure(card);
      await page.mouse.move(
        initial.x,
        initial.viewportTop + initial.viewportHeight / 2,
      );
      await page.mouse.wheel(0, -1600);
      await expect
        .poll(async () => (await measure(card)).fromBottom)
        .toBeGreaterThan(60);
      await page.getByRole("button", { name: "Scroll to bottom" }).click();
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
      writeReply(`${start}\n\n${paragraph}\n\n${end}`);
      await expect(page.getByText(end, { exact: true })).toBeInViewport();
      await expect
        .poll(async () => (await measure(card)).fromBottom)
        .toBeLessThanOrEqual(2);
      await expect(
        page.getByRole("button", { name: "Stop", exact: true }),
      ).toBeVisible();
    } finally {
      stream?.end();
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  },
);
