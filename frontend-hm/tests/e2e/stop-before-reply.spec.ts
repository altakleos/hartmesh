import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test, type Page } from "@playwright/test";

import { textOfMessage } from "@/core/threads/utils";

import {
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  type MockThread,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const question = "Can we deliver the spare parts on Monday?";
const stopped = "You stopped this before a reply began.";
const partial = "I found two boxes of spare parts.";
const newChat = "/workspace/chats/new";
const existingChat = `/workspace/chats/${MOCK_THREAD_ID}`;

async function holdFirstAnswer(page: Page) {
  const title = "Parts delivery";
  const messages: NonNullable<MockThread["messages"]> = [
    { type: "human", id: "earlier-question", content: "What is in stock?" },
    {
      type: "ai",
      id: "earlier-answer",
      content: "The spare parts are available.",
    },
  ];
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title,
        messages,
      },
    ],
  });
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          json: {
            thread_id: MOCK_THREAD_ID,
            owner_user_id: "default",
            agent_instance: null,
            metadata: {},
            values: { title },
            status: "idle",
          },
        })
      : route.fallback(),
  );
  const submissions: string[] = [];
  const cancellations: string[] = [];
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/langgraph/**/runs/stream", async (route) => {
    const payload = route.request().postDataJSON() as {
      input: { messages: Parameters<typeof textOfMessage>[0][] };
    };
    const human = payload.input.messages.find(
      (message) => message.type === "human",
    );
    submissions.push(human ? (textOfMessage(human) ?? "") : "");
    await held;
    await route.abort().catch(() => undefined);
  });
  await page.route("**/api/langgraph/**/cancel**", (route) => {
    cancellations.push(route.request().url());
    return route.fulfill({ status: 204 });
  });
  return { submissions, cancellations, release, messages };
}

async function holdStreamingAnswer(
  page: Page,
  controller: Awaited<ReturnType<typeof holdFirstAnswer>>,
) {
  const answer = { type: "ai" as const, id: "parts-answer", content: partial };
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/messages/page**`,
    (route) =>
      route.fulfill({
        json: {
          has_more: false,
          next_before_seq: null,
          data: [
            ...controller.messages,
            ...(controller.cancellations.length
              ? [
                  { type: "human", id: "parts-question", content: question },
                  { ...answer, additional_kwargs: { turn_outcome: "stopped" } },
                ]
              : []),
          ].map((content, index) => ({
            content,
            seq: index + 1,
            run_id: index < 2 ? "earlier-run" : MOCK_RUN_ID,
            metadata: { caller: "lead_agent" },
            created_at: "2026-02-01T12:00:00Z",
          })),
        },
      }),
  );
  const server = createServer((request, response) => {
    if (!acceptStreamRequest(request, response)) return;
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => {
      chunks.push(chunk);
    });
    request.on("end", () => {
      const payload = JSON.parse(Buffer.concat(chunks).toString()) as {
        input: { messages: unknown[] };
      };
      response.writeHead(200, {
        "Content-Type": "text/event-stream",
        "Content-Location": `/api/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
      });
      response.write(`: ${" ".repeat(4096)}\n\n`);
      response.write(
        `event: metadata\ndata: ${JSON.stringify({ run_id: MOCK_RUN_ID, thread_id: MOCK_THREAD_ID })}\n\n`,
      );
      response.write(
        `event: values\ndata: ${JSON.stringify({
          messages: [...payload.input.messages, answer],
        })}\n\n`,
      );
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  await connectRunStream(
    page,
    `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
  );
  return async () => {
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  };
}

test.use({ reducedMotion: "reduce" });

for (const phase of ["waiting", "streaming"] as const) {
  for (const press of ["keyboard", "pointer"] as const) {
    test(
      `${press} Stop while ${phase} gives focus back only to a keyboard reader`,
      { tag: "@phone" },
      async ({ page }, testInfo) => {
        const controller = await holdFirstAnswer(page);
        const endStream =
          phase === "streaming"
            ? await holdStreamingAnswer(page, controller)
            : undefined;
        const composer = page.getByRole("textbox", {
          name: "Message",
          exact: true,
        });
        try {
          await page.goto(phase === "streaming" ? existingChat : newChat);
          await composer.fill(question);
          await page.getByRole("button", { name: "Send", exact: true }).click();
          if (phase === "streaming") {
            await expect(
              page.getByText(partial, { exact: true }),
            ).toBeVisible();
          } else {
            await expect.poll(() => controller.submissions).toEqual([question]);
          }
          const stop = page.getByRole("button", {
            name: "Stop current work",
            exact: true,
          });
          const composerFocus = await page.evaluateHandle(() => {
            const activity = { receivedFocus: false };
            document.addEventListener("focusin", ({ target }) => {
              if (
                target instanceof Element &&
                target.matches("[data-message-box]")
              ) {
                activity.receivedFocus = true;
              }
            });
            return activity;
          });
          if (press === "keyboard") {
            await stop.focus();
            await page.keyboard.press("Enter");
            await expect(composer).toBeFocused({ timeout: 1000 });
          } else if (testInfo.project.use.hasTouch) {
            await stop.tap();
          } else {
            await stop.click();
          }
          const notice = page.getByRole("status").filter({
            hasText:
              phase === "streaming" ? "You stopped this reply." : stopped,
          });
          await expect(notice).toBeVisible();
          await expect(notice).toHaveCount(1);
          await expect(stop).toHaveCount(0);
          if (press === "keyboard") {
            await expect(
              page
                .locator('[data-slot="input-group"]')
                .filter({ has: composer }),
            ).toHaveCSS("outline-width", "2px");
            await page.keyboard.type("Check Tuesday instead.");
            await expect(composer).toHaveValue("Check Tuesday instead.");
          } else {
            await expect(composer).not.toBeFocused();
            expect(
              await composerFocus.evaluate(
                (activity) => activity.receivedFocus,
              ),
            ).toBe(false);
          }
        } finally {
          controller.release();
          await endStream?.();
        }
      },
    );
  }
}

for (const path of [newChat, existingChat]) {
  test(
    `Stop before a reply ends the wait and keeps the prompt at ${path === newChat ? "New chat" : "an open conversation"}`,
    { tag: "@phone" },
    async ({ page }) => {
      const controller = await holdFirstAnswer(page);
      const composer = page.getByRole("textbox", {
        name: "Message",
        exact: true,
      });
      try {
        await page.goto(path);
        await composer.fill(question);
        await page.getByRole("button", { name: "Send", exact: true }).click();
        await expect.poll(() => controller.submissions).toEqual([question]);
        await expect(
          page
            .getByTestId("main-message-list")
            .getByText(question, { exact: true }),
        ).toBeVisible();
        await expect(composer).toHaveValue("");
        const wait = page.getByTestId("run-activity");
        await expect(wait).toBeVisible();
        const stop = page.getByRole("button", {
          name: "Stop current work",
          exact: true,
        });
        await stop.click();
        const notice = page.getByRole("status").filter({ hasText: stopped });
        await expect(notice).toBeVisible({ timeout: 1000 });
        await expect(wait).toHaveCount(0);
        await expect(stop).toHaveCount(0);
        await expect(
          page.getByRole("button", { name: /Options/ }),
        ).toBeVisible();
        await expect(composer).toHaveValue("");
        expect(controller.cancellations).toEqual([]);
        await page.clock.install();
        await page.clock.fastForward(30_000);
        await expect(notice).toBeVisible();
        await expect(
          page
            .getByTestId("main-message-list")
            .getByText(question, { exact: true }),
        ).toBeVisible();
        await notice.getByRole("button", { name: "Ask again" }).click();
        await expect
          .poll(() => controller.submissions)
          .toEqual([question, question]);
        await expect(wait).toBeVisible();
        await expect(notice).toHaveCount(0);
        await expect(
          page
            .getByTestId("main-message-list")
            .getByText(question, { exact: true }),
        ).toHaveCount(1);
      } finally {
        controller.release();
      }
    },
  );
}

test(
  "reloading a stopped New chat restores the question as a draft",
  { tag: "@phone" },
  async ({ page }) => {
    const controller = await holdFirstAnswer(page);
    const composer = page.getByRole("textbox", {
      name: "Message",
      exact: true,
    });
    try {
      await page.goto(newChat);
      await composer.fill(question);
      await page.getByRole("button", { name: "Send", exact: true }).click();
      await expect.poll(() => controller.submissions).toEqual([question]);
      await page
        .getByRole("button", { name: "Stop current work", exact: true })
        .click();
      await expect(page.getByText(stopped, { exact: true })).toBeVisible();
      await page.reload();
      await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
      await expect(composer).toHaveValue(question);
      await expect(page.getByText(stopped, { exact: true })).toHaveCount(0);
      await expect(page.getByTestId("main-message-list")).toHaveCount(0);
    } finally {
      controller.release();
    }
  },
);

test("a later read shows the server's reply to the locally stopped message", async ({
  page,
}) => {
  const controller = await holdFirstAnswer(page);
  const composer = page.getByRole("textbox", { name: "Message", exact: true });
  const answer = "Monday delivery is booked.";
  try {
    await page.goto(existingChat);
    await composer.fill(question);
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect.poll(() => controller.submissions).toEqual([question]);
    await page
      .getByRole("button", { name: "Stop current work", exact: true })
      .click();
    await expect(page.getByText(stopped, { exact: true })).toBeVisible();
    controller.messages.push(
      { type: "human", id: "recorded-question", content: question },
      { type: "ai", id: "recorded-answer", content: answer },
    );
    await page.reload();
    await expect(page.getByText(answer, { exact: true })).toBeVisible();
    await expect(page.getByText(stopped, { exact: true })).toHaveCount(0);
    await expect(composer).toHaveValue("");
  } finally {
    controller.release();
  }
});
