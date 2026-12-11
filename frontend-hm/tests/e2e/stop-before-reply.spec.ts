import { expect, test, type Page } from "@playwright/test";

import { textOfMessage } from "@/core/threads/utils";

import {
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  type MockThread,
} from "./utils/mock-api";

const question = "Can we deliver the spare parts on Monday?";
const stopped = "You stopped this before a reply began.";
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

test.use({ reducedMotion: "reduce" });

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
        const stop = page.getByRole("button", { name: "Stop", exact: true });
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
      await page.getByRole("button", { name: "Stop", exact: true }).click();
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
    await page.getByRole("button", { name: "Stop", exact: true }).click();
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
