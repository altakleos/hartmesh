import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const question = {
  type: "human",
  id: "count-question",
  content: "When is the next stock count?",
};
const stored = { query: "3f9a01bc" };
const saved = [
  question,
  {
    type: "ai",
    id: "look",
    content: "",
    run_id: "run-1",
    additional_kwargs: { deerflow_lookups: ["l1", "l2"] },
    tool_calls: [
      { id: "l1", name: "memory_search", args: stored },
      { id: "l2", name: "memory_search", args: stored },
    ],
  },
  ...["l1", "l2"].map((id) => ({
    type: "tool",
    id: `result-${id}`,
    tool_call_id: id,
    name: "memory_search",
    content: "",
    run_id: "run-1",
    additional_kwargs: { deerflow_lookups: [id] },
  })),
  {
    type: "ai",
    id: "answer",
    content: "The next count is on Friday.",
    run_id: "run-1",
  },
];

/** The call arrives in pieces and the run stays open before any result. */
async function heldRun() {
  const piece = (args: object) => ({
    type: "AIMessageChunk",
    id: "looking",
    content: "",
    ...args,
  });
  const events = [
    {
      event: "metadata",
      data: { run_id: "run-live", thread_id: MOCK_THREAD_ID },
    },
    { event: "values", data: { messages: [question] } },
    ...[
      piece({
        additional_kwargs: { deerflow_lookups: ["l1"] },
        tool_call_chunks: [
          { id: "l1", index: 0, name: "memory_search", args: "" },
        ],
      }),
      piece({ tool_call_chunks: [{ index: 0, args: "" }] }),
    ].map((message) => ({ event: "messages", data: [message, {}] })),
  ];
  const server = createServer((request, response) => {
    // WebKit asks first, and waits for an answer before it posts the run.
    if (request.method === "OPTIONS") {
      response.writeHead(204, {
        "Access-Control-Allow-Origin": request.headers.origin ?? "*",
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Headers":
          request.headers["access-control-request-headers"] ?? "",
      });
      response.end();
      return;
    }
    response.writeHead(200, {
      "Access-Control-Allow-Credentials": "true",
      "Access-Control-Allow-Origin": request.headers.origin ?? "*",
      "Content-Type": "text/event-stream",
    });
    response.write(
      events
        .map((e) => `event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`)
        .join(""),
    );
  });
  await new Promise<void>((resolve) =>
    server.listen(0, "127.0.0.1", () => resolve()),
  );
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/`,
    close() {
      server.closeAllConnections();
      server.close();
    },
  };
}

async function expectPlainLine(page: Page) {
  const steps = page.getByRole("button", { name: /^1 step ·/ });
  await steps.click();
  const line = page.getByText("Looked in its memory", { exact: true });
  await expect(line).toHaveCount(1);
  await expect(line).toBeVisible();
  await expect(
    page.locator("details").filter({ hasText: "Looked in its memory" }),
  ).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText("memory_search");
  await expect(page.locator("body")).not.toContainText("3f9a01bc");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
}

test("@phone a saved lookup is one line with nothing to open", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Stock count", messages: saved },
    ],
  });
  await page.goto(chat);
  await expect(page.getByText("The next count is on Friday.")).toBeVisible();
  await expectPlainLine(page);
  await page.reload();
  await expectPlainLine(page);
});

test("@phone a lookup shows while the reply is still being written", async ({
  page,
}) => {
  const run = await heldRun();
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Stock count", messages: [] },
    ],
  });
  await page.route("**/api/langgraph/threads/*/runs/stream", (route) =>
    route.continue({ url: run.url }),
  );
  try {
    await page.goto(chat);
    const composer = page.getByPlaceholder("Type your message");
    await composer.fill(question.content);
    await composer.press("Enter");
    await expectPlainLine(page);
  } finally {
    run.close();
  }
});
