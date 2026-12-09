import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import type { Message } from "@langchain/langgraph-sdk";
import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  mockLangGraphAPI,
  handleRunStream,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const sent = "What is the next step for this draft?";
const short = "Review the draft together, then send it to the team.";
const history = (count: number) =>
  Array.from(
    { length: count },
    (_, index): Message => ({
      id: `history-${index}`,
      type: index % 2 === 0 ? "human" : "ai",
      content: `Earlier conversation message ${index}`,
    }),
  );

async function heldChat(
  page: Page,
  count: number,
  agent: boolean,
  text = sent,
) {
  const messages = history(count);
  const thread = {
    thread_id: MOCK_THREAD_ID,
    title: "Conversation",
    messages: [...messages],
  };
  mockLangGraphAPI(page, {
    threads: [thread],
    agents: [{ name: "test-agent", description: "A helpful agent" }],
  });
  let response: ServerResponse | undefined;
  const frame = (event: string, data: unknown) =>
    response!.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  const server = createServer((request, res) => {
    if (!acceptStreamRequest(request, res)) return;
    response = res;
    res.writeHead(200, {
      "Content-Location": `/api/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
      "Cache-Control": "no-cache",
      "Content-Type": "text/event-stream",
    });
    // Send enough data for the browser to start consuming a held-open stream.
    res.write(`: ${" ".repeat(4096)}\n\n`);
    frame("metadata", { run_id: MOCK_RUN_ID, thread_id: MOCK_THREAD_ID });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  await connectRunStream(
    page,
    `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
  );
  await page.goto(
    `/workspace/${agent ? "agents/test-agent/" : ""}chats/${MOCK_THREAD_ID}`,
    { waitUntil: "domcontentloaded" },
  );
  const composer = page.getByPlaceholder("Type your message");
  const row = page
    .getByText(text, { exact: true })
    .locator("xpath=ancestor::*[@data-message-group-index][1]");
  const viewport = page
    .getByTestId("main-message-list")
    .locator(":scope > div")
    .first();
  return {
    composer,
    row,
    viewport,
    async send() {
      await composer.fill(text);
      await composer.press("Enter");
      await expect.poll(() => Boolean(response)).toBe(true);
    },
    reply(content: string) {
      thread.messages.splice(
        messages.length,
        thread.messages.length,
        { id: "server-human", type: "human", content: text },
        { id: "server-assistant", type: "ai", content },
      );
      frame("values", { messages: thread.messages });
    },
    step(description: string, done = false) {
      thread.messages.splice(
        messages.length,
        thread.messages.length,
        { id: "server-human", type: "human", content: text },
        {
          id: "server-tool-call",
          type: "ai",
          content: "",
          tool_calls: [
            {
              name: "bash",
              id: "schedule-check",
              args: { description, command: "python3 check.py" },
            },
          ],
        },
        ...(done
          ? [
              {
                id: "server-tool-result",
                type: "tool" as const,
                content: "Done",
                name: "bash",
                tool_call_id: "schedule-check",
              },
            ]
          : []),
      );
      frame("values", { messages: thread.messages });
    },
    finish() {
      frame("end", {});
      response!.end();
    },
    async close() {
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    },
  };
}

async function offset(row: Locator, viewport: Locator) {
  const [rowBox, viewportBox] = await Promise.all([
    row.boundingBox(),
    viewport.boundingBox(),
  ]);
  return rowBox && viewportBox ? Math.round(rowBox.y - viewportBox.y) : -10000;
}

for (const [width, height, count, agent] of [
  [390, 844, 10, false],
  [360, 640, 80, true],
] as const) {
  test(
    `sent row stays in view through reply and resize (${width}px, ${count} messages)`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width, height });
      const chat = await heldChat(page, count, agent);
      try {
        await chat.send();
        const aligned = () =>
          expect
            .poll(async () =>
              Math.abs((await offset(chat.row, chat.viewport)) - 16),
            )
            .toBeLessThanOrEqual(2);
        await aligned();
        chat.reply(short);
        await expect(page.getByText(short)).toBeVisible();
        await aligned();
        await page.setViewportSize({ width, height: height - 120 });
        await aligned();
        await page.setViewportSize({ width, height });
        await aligned();
        chat.finish();
        await expect(page.getByTestId("latest-reply-actions")).toBeVisible();
        await expect(chat.composer).toBeInViewport({ ratio: 1 });
        await aligned();
        await expect(
          page.getByRole("button", { name: /scroll to bottom/i }),
        ).toBeHidden();
        await test.info().attach("Sent question, reply and composer", {
          body: await page.screenshot({ animations: "disabled" }),
          contentType: "image/png",
        });
      } finally {
        await chat.close();
      }
    },
  );

  test(
    `a long answer grows below the sent row and the jump reaches the real bottom (${width}px)`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width, height });
      const chat = await heldChat(page, count, agent);
      try {
        await chat.send();
        await expect.poll(() => offset(chat.row, chat.viewport)).toBe(16);
        const long = Array.from(
          { length: 35 },
          (_, i) => `Paragraph ${i + 1} about the conversation.`,
        ).join("\n\n");
        chat.reply(long);
        const jump = page.getByRole("button", { name: /scroll to bottom/i });
        await expect(jump).toBeVisible();
        await expect.poll(() => offset(chat.row, chat.viewport)).toBe(16);
        await jump.click();
        await expect(
          page.getByText("Paragraph 35 about the conversation."),
        ).toBeInViewport();
        await expect
          .poll(() =>
            chat.viewport.evaluate(
              (v) => v.scrollHeight - v.clientHeight - v.scrollTop,
            ),
          )
          .toBeLessThanOrEqual(2);
      } finally {
        await chat.close();
      }
    },
  );

  test(
    `a message taller than the viewport keeps the ordinary bottom-follow behavior (${width}px)`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width, height });
      const text = "Sentence with enough words to wrap on a phone. "
        .repeat(80)
        .trim();
      const chat = await heldChat(page, count, agent, text);
      try {
        await chat.send();
        await expect
          .poll(() => chat.row.evaluate((r) => r.clientHeight))
          .toBeGreaterThan(await chat.viewport.evaluate((v) => v.clientHeight));
        await expect
          .poll(() => offset(chat.row, chat.viewport))
          .toBeLessThan(0);
        await expect
          .poll(() =>
            chat.viewport.evaluate(
              (viewport) =>
                viewport.scrollHeight -
                viewport.clientHeight -
                viewport.scrollTop,
            ),
          )
          .toBeLessThanOrEqual(2);
        chat.reply(short);
        await expect(page.getByText(short)).toBeInViewport();
      } finally {
        await chat.close();
      }
    },
  );
}

test(
  "keyboard scrolling releases the held row while the answer is arriving",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const chat = await heldChat(page, 20, false);
    try {
      await chat.send();
      await expect.poll(() => offset(chat.row, chat.viewport)).toBe(16);
      await chat.viewport.evaluate((v) => {
        v.tabIndex = 0;
        v.focus({ preventScroll: true });
      });
      await page.keyboard.press("PageUp");
      await expect
        .poll(() => offset(chat.row, chat.viewport))
        .toBeGreaterThan(100);
      chat.reply(short);
      await expect(page.getByText(short)).toBeAttached();
      await page.setViewportSize({ width: 390, height: 754 });
      await expect
        .poll(() => offset(chat.row, chat.viewport))
        .toBeGreaterThan(100);
      await expect(chat.viewport).toBeFocused();
    } finally {
      await chat.close();
    }
  },
);

for (const holdJournal of [false, true]) {
  test(
    `the first admitted send survives new-chat URL replacement and reload (${holdJournal ? "late" : "immediate"} journal)`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      const human = { id: "first-human", type: "human", content: sent };
      const answer = {
        id: "msg-ai-1",
        type: "ai",
        content: "Hello from DeerFlow!",
      };
      // New threads start empty. The journal and the stream receipt identify
      // the same run even when their updates reach the view in different orders.
      const journal: Record<string, unknown>[] = [];
      mockLangGraphAPI(page, {
        createdThreadMessages: journal,
        runStreamHandler: (route) => {
          journal.push(
            ...[human, answer].map((message) => ({
              ...message,
              run_id: MOCK_RUN_ID,
            })),
          );
          return handleRunStream(route, {}, [human], {
            responseMessage: answer,
          });
        },
      });
      let releaseJournal: () => void = () => undefined;
      let requested = false;
      const journalPage = /\/api\/threads\/[^/]+\/messages\/page/;
      if (holdJournal) {
        const gate = new Promise<void>((resolve) => {
          releaseJournal = resolve;
        });
        await page.route(journalPage, async (route) => {
          requested = true;
          await gate;
          await route.fallback();
        });
      }
      try {
        await page.goto("/workspace/chats/new", {
          waitUntil: "domcontentloaded",
        });
        const composer = page.getByPlaceholder("Type your message");
        await composer.fill(sent);
        await expect(
          page.getByRole("button", { name: "Send", exact: true }),
        ).toBeEnabled();
        await composer.press("Enter");
        const viewport = page
          .getByTestId("main-message-list")
          .locator(":scope > div")
          .first();
        const row = page
          .getByText(sent, { exact: true })
          .locator("xpath=ancestor::*[@data-message-group-index][1]");
        await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
        await expect(page).not.toHaveURL(/\/new$/);
        await expect(row).toHaveCount(1);
        const expectAligned = () =>
          expect
            .poll(async () => Math.abs((await offset(row, viewport)) - 16))
            .toBeLessThanOrEqual(2);
        await expectAligned();
        if (holdJournal) {
          await expect.poll(() => requested).toBe(true);
          await expect(page.getByTestId("latest-reply-actions")).toBeVisible();
          const delivered = page.waitForResponse(journalPage);
          releaseJournal();
          await (await delivered).finished();
          await expect(
            viewport.getByRole("button", { name: /loading/i }),
          ).toBeHidden();
          await expect(row).toHaveCount(1);
          await expectAligned();
        }
        await page.reload({ waitUntil: "domcontentloaded" });
        await expect(composer).toBeVisible({ timeout: 15_000 });
        await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
        await expect
          .poll(() =>
            viewport.evaluate(
              (v) =>
                parseFloat(
                  (v.firstElementChild?.lastElementChild as HTMLElement)?.style
                    .marginBottom,
                ) || 0,
            ),
          )
          .toBe(0);
      } finally {
        releaseJournal();
      }
    },
  );
}

test(
  "the waiting sentence wraps while its original turn clock stays visible",
  { tag: "@phone" },
  async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    const chat = await heldChat(page, 4, false);
    try {
      await chat.send();
      const activity = page.getByTestId("run-activity");
      const label = activity.getByRole("status");
      const clock = activity.locator(".tabular-nums");
      await expect(label).toHaveText("Working…");
      const before = Number.parseInt(await clock.innerText(), 10);
      const description =
        "Checking each delivery against the order sheet before confirming the supplier can meet the promised dates this week";
      chat.step(description);
      await expect(label).toHaveText(description + "…");
      await expect(clock).toBeVisible();
      await expect(clock).toHaveAttribute("aria-hidden", "true");
      expect(
        await label.evaluate((element) => element.getClientRects().length),
      ).toBeGreaterThan(1);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBeLessThanOrEqual(320);
      await expect
        .poll(async () => Number.parseInt(await clock.innerText(), 10))
        .toBeGreaterThan(before);
      const elapsed = Number.parseInt(await clock.innerText(), 10);
      chat.step(description, true);
      await expect(label).toHaveText("Working…");
      expect(
        Number.parseInt(await clock.innerText(), 10),
      ).toBeGreaterThanOrEqual(elapsed);
    } finally {
      await chat.close();
    }
  },
);

for (const followEnd of [false, true]) {
  test(
    `a completed long reply keeps the reader at the ${followEnd ? "end" : "top"}`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height: 640 });
      const chat = await heldChat(page, 24, false);
      const read = () =>
        chat.viewport.evaluate((element) => ({
          top: element.scrollTop,
          remaining:
            element.scrollHeight - element.clientHeight - element.scrollTop,
        }));
      try {
        await chat.send();
        await expect.poll(() => offset(chat.row, chat.viewport)).toBe(16);
        chat.reply(
          Array.from(
            { length: 36 },
            (_, index) =>
              `Paragraph ${index + 1}. Check the order information before confirming the delivery.`,
          ).join("\n\n"),
        );
        await expect(page.getByText(/Paragraph 36/)).toBeAttached();
        const jump = page.getByRole("button", { name: "Scroll to bottom" });
        await expect(jump).toBeVisible();
        if (followEnd) {
          await jump.click();
          await expect
            .poll(async () => (await read()).remaining)
            .toBeLessThanOrEqual(2);
        } else {
          await expect.poll(() => offset(chat.row, chat.viewport)).toBe(16);
        }
        const before = await read();
        chat.finish();
        await expect(page.getByTestId("latest-reply-actions")).toBeVisible();
        // The visual settlement can extend beyond the first paint.
        await new Promise((resolve) => setTimeout(resolve, 1000));
        const after = await read();
        if (followEnd) {
          expect(after.remaining).toBeLessThanOrEqual(2);
        } else {
          expect(after.top).toBe(before.top);
          await expect(jump).toBeVisible();
        }
      } finally {
        await chat.close();
      }
    },
  );
}
