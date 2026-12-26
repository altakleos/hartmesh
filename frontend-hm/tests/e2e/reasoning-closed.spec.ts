import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test, type Page } from "@playwright/test";

import { chooseConversationAction } from "./utils/conversation-menu";
import {
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_SIDECAR_THREAD_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const human = (id: string, content: string) => ({ type: "human", id, content });
const ai = (id: string, reasoning_content: string, content = "") => ({
  type: "ai",
  id,
  content,
  additional_kwargs: { reasoning_content },
});
const EARLIER = "The trains come first.";
const THOUGHT = "Mondays are full, so I look at Tuesday.";
const HISTORY = [
  human("ask", "Plan the visit"),
  ai("plan", EARLIER, "Take the early train."),
];

const reasoning = (page: Page) =>
  page.getByRole("button", { name: /^(?:Reasoning|Thinking)$/ });

/** Notes each time one of the texts is in the page, however briefly. */
async function watchFor(page: Page, texts: string[]) {
  await page.addInitScript((wanted) => {
    const seen: string[] = [];
    Reflect.set(window, "__seen", seen);
    new MutationObserver(() => {
      const text = document.body?.textContent ?? "";
      for (const one of wanted) {
        if (text.includes(one) && !seen.includes(one)) seen.push(one);
      }
    }).observe(document, {
      childList: true,
      characterData: true,
      subtree: true,
    });
  }, texts);
  return () => page.evaluate(() => Reflect.get(window, "__seen") as string[]);
}

/** A conversation whose replies are written step by step by the test. */
async function openStreamingChat(page: Page, path: string) {
  const messages: ReturnType<typeof human | typeof ai>[] = [...HISTORY];
  let response: ServerResponse | undefined;
  let runs = 0;
  const frame = (event: string, payload: unknown) =>
    `event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`;
  const server = createServer((req, res) => {
    if (!acceptStreamRequest(req, res)) return;
    const run_id = `${MOCK_RUN_ID.slice(0, -1)}${++runs}`;
    res.writeHead(200, {
      "Content-Location": `/api/threads/${MOCK_THREAD_ID}/runs/${run_id}`,
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
    });
    res.write(frame("metadata", { thread_id: MOCK_THREAD_ID, run_id }));
    response = res;
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  mockLangGraphAPI(page, {
    agents: [{ name: "test-agent", description: "Plans", system_prompt: "" }],
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Visit", messages }],
  });
  await connectRunStream(
    page,
    `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
  );
  await page.goto(path);
  await expect(page.getByText("Take the early train.")).toBeVisible();
  return {
    async ask(id: string, text: string) {
      response = undefined;
      await page.getByPlaceholder("Type your message").fill(text);
      await page.getByRole("button", { name: "Send", exact: true }).click();
      await expect.poll(() => response !== undefined).toBe(true);
      messages.push(human(id, text));
      response!.write(frame("values", { messages }));
    },
    write(message: ReturnType<typeof ai>) {
      const at = messages.findIndex(({ id }) => id === message.id);
      if (at < 0) messages.push(message);
      else messages[at] = message;
      response!.write(frame("values", { messages }));
    },
    async finish() {
      response!.end(frame("end", {}));
      await expect(
        page.getByRole("button", { name: "Stop current work", exact: true }),
      ).toHaveCount(0);
      await expect(page.getByTestId("latest-reply-actions")).toBeVisible();
    },
    close() {
      server.closeAllConnections();
      server.close();
    },
  };
}

for (const [name, path] of [
  ["a chat", `/workspace/chats/${MOCK_THREAD_ID}`],
  [
    "a custom agent's chat",
    `/workspace/agents/test-agent/chats/${MOCK_THREAD_ID}`,
  ],
] as const) {
  test(`reasoning stays closed while ${name} writes, afterwards and on reload @phone`, async ({
    page,
  }) => {
    const seen = await watchFor(page, [EARLIER, THOUGHT]);
    const chat = await openStreamingChat(page, path);
    try {
      await expect(reasoning(page)).toHaveCount(1);
      await chat.ask("ask-2", "And which day?");
      chat.write(ai("day", THOUGHT));
      await expect(reasoning(page)).toHaveCount(2);
      await expect(reasoning(page).last()).toHaveAttribute(
        "aria-expanded",
        "false",
      );

      // A long thought must not look stuck: the wait is named and counted.
      const activity = page.getByTestId("run-activity");
      await expect(activity.getByRole("status")).toHaveText(/Working/);
      const before = await activity.textContent();
      await expect.poll(() => activity.textContent()).not.toBe(before);

      chat.write(ai("day", THOUGHT, "Tuesday morning."));
      await expect(page.getByText("Tuesday morning.")).toBeVisible();
      await chat.finish();
      // Longer than the pause after which it used to close by itself.
      await page.waitForTimeout(1_500);
      for (const one of await reasoning(page).all())
        await expect(one).toHaveAttribute("aria-expanded", "false");
      expect(await seen()).toEqual([]);

      await page.reload();
      await expect(page.getByText("Tuesday morning.")).toBeVisible();
      await expect(reasoning(page)).toHaveCount(2);
      expect(await seen()).toEqual([]);
    } finally {
      chat.close();
    }
  });
}

test("reasoning written inside the answer is never seen while a chat loads @phone", async ({
  page,
}) => {
  const seen = await watchFor(page, [EARLIER, THOUGHT, "<think>"]);
  // The words stand there until the list of messages has arrived.
  await page.addInitScript(() => {
    new MutationObserver(() => {
      if (
        document
          .querySelector('div[aria-label="Conversation"]:not([role])')
          ?.textContent?.includes("Take the early train.")
      )
        Reflect.set(window, "__placeholder", true);
    }).observe(document, { childList: true, subtree: true });
  });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Visit",
        messages: [
          human("ask", "Plan the visit"),
          {
            type: "ai",
            id: "plan",
            content: `<think>${EARLIER}</think>\n\nTake the early train.`,
          },
          human("ask-2", "And which day?"),
          { type: "ai", id: "day", content: `<think>${THOUGHT}` },
        ],
      },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(reasoning(page)).toHaveCount(2);
  expect(await page.evaluate(() => Reflect.get(window, "__placeholder"))).toBe(
    true,
  );
  expect(await seen()).toEqual([]);
});

test("closing reasoning in a short chat leaves nothing to scroll @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  mockLangGraphAPI(page, {
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Visit", messages: HISTORY }],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const beyond = () =>
    page
      .getByRole("region", { name: "Conversation" })
      .evaluate(({ parentElement: scroller }) => {
        return scroller!.scrollHeight - scroller!.clientHeight;
      });
  await reasoning(page).click();
  await expect(page.getByText(EARLIER)).toBeVisible();
  await reasoning(page).click();
  await expect(page.getByText(EARLIER)).toHaveCount(0);
  await page.waitForTimeout(400);
  expect(await beyond()).toBe(0);
});

for (const by of ["a press", "the keyboard", "a press at the end"] as const) {
  test(`reasoning opened by ${by} stays open and in place until it is closed @phone`, async ({
    page,
  }) => {
    const chat = await openStreamingChat(
      page,
      `/workspace/chats/${MOCK_THREAD_ID}`,
    );
    const latest = reasoning(page).last();
    const top = async () => Math.round((await latest.boundingBox())!.y);
    const toggle = async (key: string) => {
      if (by !== "the keyboard") return latest.click();
      await latest.focus();
      await page.keyboard.press(key);
    };
    try {
      await chat.ask("ask-2", "And which day?");
      chat.write(ai("day", THOUGHT));
      await expect(reasoning(page)).toHaveCount(2);
      if (by === "a press at the end") {
        // The reader scrolled, so the page follows the end of the answer.
        await page.getByRole("region", { name: "Conversation" }).focus();
        await page.keyboard.press("End");
      }
      await page.waitForTimeout(400);
      const place = await top();
      await toggle("Enter");
      await expect(latest).toHaveAttribute("aria-expanded", "true");
      await expect(page.getByText(THOUGHT)).toBeVisible();
      await expect(page.getByText(EARLIER)).toHaveCount(0);
      await page.waitForTimeout(400);
      expect(await top()).toBe(place);

      const longer = Array.from(
        { length: 12 },
        (_, index) => `${THOUGHT} Point ${index + 1}.`,
      ).join("\n\n");
      chat.write(ai("day", longer));
      await expect(page.getByText("Point 12.")).toBeAttached();
      chat.write(ai("day", longer, "Tuesday morning."));
      await expect(page.getByText("Tuesday morning.")).toBeAttached();
      await page.waitForTimeout(400);
      expect(await top()).toBe(place);

      await chat.finish();
      await page.waitForTimeout(1_500);
      await expect(latest).toHaveAttribute("aria-expanded", "true");
      await expect(page.getByText("Point 12.")).toBeAttached();
      expect(await top()).toBe(place);
      if (by === "the keyboard") await expect(latest).toBeFocused();

      // The next answer starts closed; the opened one is left alone.
      await chat.ask("ask-3", "And the hotel?");
      chat.write(ai("hotel", "Near the station."));
      await expect(reasoning(page)).toHaveCount(3);
      await expect(latest).toHaveAttribute("aria-expanded", "false");
      await expect(reasoning(page).nth(1)).toHaveAttribute(
        "aria-expanded",
        "true",
      );
      chat.write(ai("hotel", "Near the station.", "The one by the bridge."));
      await chat.finish();
      await expect(latest).toHaveAttribute("aria-expanded", "false");

      for (const again of [false, true]) {
        if (again) await page.reload();
        await expect(page.getByText("The one by the bridge.")).toBeVisible();
        await toggle("Enter");
        await expect(page.getByText("Near the station.")).toBeVisible();
        // At the very end, a conversation that gets shorter would slip down.
        await page.getByRole("region", { name: "Conversation" }).focus();
        await page.keyboard.press("End");
        await page.waitForTimeout(400);
        const before = await top();
        await toggle("Space");
        await expect(latest).toHaveAttribute("aria-expanded", "false");
        await expect(page.getByText("Near the station.")).toHaveCount(0);
        await page.waitForTimeout(400);
        expect(await top()).toBe(before);
        // Pressed again where it is, it opens again.
        await toggle("Enter");
        await page.waitForTimeout(400);
        await expect(latest).toHaveAttribute("aria-expanded", "true");
        expect(await top()).toBe(before);
      }
    } finally {
      chat.close();
    }
  });
}

test("reasoning in the side chat is closed until it is pressed @phone", async ({
  page,
}) => {
  const seen = await watchFor(page, [THOUGHT]);
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Visit", messages: HISTORY },
      {
        thread_id: MOCK_SIDECAR_THREAD_ID,
        title: "Side chat",
        metadata: {
          deerflow_sidecar: true,
          parent_thread_id: MOCK_THREAD_ID,
          sidecar_context_type: "referenced_message",
          referenced_message_id: "plan",
          referenced_message_ids: ["plan"],
          referenced_message_role: "assistant",
          referenced_message_roles: ["assistant"],
        },
        messages: [
          human("side-ask", "Which day?"),
          ai("side", THOUGHT, "Tuesday morning."),
        ],
      },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("Take the early train.")).toBeVisible();
  await chooseConversationAction(page, "sidecar-header-trigger");
  const list = page.getByTestId("sidecar-message-list");
  await expect(list.getByText("Tuesday morning.")).toBeVisible();
  await page.waitForTimeout(1_500);
  expect(await seen()).toEqual([]);
  const trigger = list.getByRole("button", { name: "Reasoning", exact: true });
  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(list.getByText(THOUGHT)).toBeVisible();
});
