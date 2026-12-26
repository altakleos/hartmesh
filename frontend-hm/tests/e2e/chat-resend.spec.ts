import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test } from "@playwright/test";

import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const question = { type: "human", id: "ask", content: "Find a time to meet" };
const notice = {
  type: "ai",
  id: "miss",
  content: "Stored text",
  additional_kwargs: {
    error_type: "model_failure",
    error_reason: "did_not_answer",
    deerflow_error_fallback: true,
  },
};
const source = {
  text: question.content,
  files: [
    {
      filename: "hours.txt",
      status: "uploaded",
      size: 100,
      path: "/mnt/user-data/uploads/hours.txt",
    },
  ],
  knowledge_scope: { version: 1, mode: "selected", dataset_ids: ["hours"] },
};
const options = { name: "Send again", exact: true };

test("a resend refused with no model gives the administrator a way to settings @phone", async ({
  page,
}) => {
  let refused = false;
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Meeting",
        messages: [question, notice],
      },
    ],
    runStreamHandler: async (route) => {
      refused = true;
      await route.fulfill({
        status: 409,
        json: { detail: { code: "no_model", message: "Internal reason" } },
      });
    },
  });
  await page.route("**/api/models", (route) =>
    route.fulfill({
      json: {
        models: refused
          ? []
          : [
              {
                name: "usual",
                display_name: "Usual",
                model: "usual",
                id: "usual",
                supports_thinking: false,
              },
            ],
        token_usage: { enabled: false },
      },
    }),
  );
  await page.route("**/runs/resend/prepare", (route) =>
    route.fulfill({
      json: { text: question.content, files: [], knowledge_scope: null },
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.getByRole("button", options).click();
  const availability = page.getByTestId("model-availability");
  await expect(
    availability.getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  await expect(
    page.getByText(
      /Ask an administrator\.|Internal reason|A new reply could not be started/,
    ),
  ).toHaveCount(0);
});

for (const custom of [false, true]) {
  test(`resend a saved message in a ${custom ? "custom agent" : "regular"} chat @phone`, async ({
    page,
  }) => {
    const messages: Record<string, unknown>[] = [
      { ...question, id: "first", content: "Hello" },
      { ...notice, id: "old" },
      { ...question, additional_kwargs: { files: source.files } },
      notice,
      { type: "human", id: "later", content: "What day?" },
      { type: "ai", id: "later-response", content: "Monday." },
    ];
    const submissions: Record<string, unknown>[] = [];
    const preps: unknown[] = [];
    mockLangGraphAPI(page, {
      threads: [
        { thread_id: MOCK_THREAD_ID, title: "Morning plans", messages },
      ],
      runStreamHandler: async (route) => {
        const data = route.request().postDataJSON() as {
          input: { messages: Record<string, unknown>[] };
        };
        submissions.push(data);
        messages.push({ ...data.input.messages[0], id: "new-input" });
        const answer = { type: "ai", id: "response", content: "Good morning." };
        const body = [...messages];
        messages.push(answer);
        return handleRunStream(route, {}, body, { responseMessage: answer });
      },
    });
    await page.route("**/api/models", (route) =>
      route.fulfill({
        json: {
          models: ["plain", "second"].map((name) => ({
            id: name,
            name,
            model: name,
            display_name: name,
            supports_thinking: true,
            answering: false,
            default: name === "plain",
          })),
          token_usage: { enabled: false },
        },
      }),
    );
    if (custom)
      await page.route("**/api/agents/office", (route) =>
        route.fulfill({
          json: { name: "office", model: "plain", description: "Scheduling" },
        }),
      );
    let release!: () => void;
    const paused = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/runs/resend/prepare", async (route) => {
      preps.push(route.request().postDataJSON());
      await paused;
      await route.fulfill({ json: source });
    });
    await page.goto(
      `/workspace/${custom ? "agents/office/" : ""}chats/${MOCK_THREAD_ID}`,
    );
    const failures = page.getByTestId("model-failure");
    await expect(failures).toHaveCount(2);
    await expect(failures.first().getByRole("button", options)).toHaveCount(0);
    const retry = failures.last().getByRole("button", options);
    await expect(retry).toBeVisible();
    await page.getByTestId("composer-options").click();
    await page.getByRole("combobox", { name: "Model" }).selectOption("second");
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("composer-options")).toBeFocused();
    const draft = page.getByPlaceholder("Type your message");
    await draft.fill("Still editing");
    await retry.press("Enter");
    await expect.poll(() => preps).toEqual([{ message_id: notice.id }]);
    await page.keyboard.press("Enter");
    release();
    await expect(page.getByText("Good morning.")).toBeVisible();
    expect(preps).toHaveLength(1);
    expect(submissions).toHaveLength(1);
    expect(submissions[0]).not.toHaveProperty("checkpoint");
    expect(submissions[0]?.context).toMatchObject({
      model_name: "second",
      ...(custom ? { agent_name: "office" } : {}),
    });
    expect(submissions[0]?.input).toEqual({
      messages: [
        {
          type: "human",
          content: [{ type: "text", text: source.text }],
          additional_kwargs: {
            files: source.files,
            knowledge_scope: source.knowledge_scope,
            resend_of: notice.id,
          },
        },
      ],
    });
    await expect(draft).toHaveValue("Still editing");
    await expect(failures).toHaveCount(2);
    await expect(failures.last()).toBeFocused();
    await expect(page.getByRole("button", options)).toHaveCount(0);
    await page.reload();
    await expect(failures).toHaveCount(2);
    await expect(page.getByRole("button", options)).toHaveCount(0);
  });
}

test("unavailable attachments leave the message and retry in place @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Meeting",
        messages: [question, notice],
      },
    ],
  });
  let sent = false;
  await page.route("**/runs/stream", (route) => {
    sent = true;
    return route.abort();
  });
  await page.route("**/runs/resend/prepare", (route) =>
    route.fulfill({ status: 409, json: { detail: "private diagnostics" } }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const retry = page.getByRole("button", options);
  await retry.click();
  await expect(
    page.getByText("A new reply could not be started. Try again."),
  ).toBeVisible();
  await expect(retry).toBeEnabled();
  await expect(page.getByText("private diagnostics")).toHaveCount(0);
  expect(sent).toBe(false);
});

test("a model returning to service shows the ordinary wait until a reply arrives @phone", async ({
  page,
}) => {
  let response!: ServerResponse;
  const copy = {
    ...question,
    id: "again",
    additional_kwargs: { resend_of: notice.id },
  };
  const messages = [question, notice];
  const frame = (event: string, payload: unknown) =>
    `event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`;
  const server = createServer((req, res) => {
    if (!acceptStreamRequest(req, res)) return;
    response = res;
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
    });
    res.write(
      frame("metadata", { thread_id: MOCK_THREAD_ID, run_id: MOCK_RUN_ID }) +
        frame("values", { messages: [...messages, copy] }),
    );
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    mockLangGraphAPI(page, {
      threads: [{ thread_id: MOCK_THREAD_ID, title: "Meeting", messages }],
    });
    await page.route("**/runs/resend/prepare", (route) =>
      route.fulfill({
        json: { text: question.content, files: [], knowledge_scope: null },
      }),
    );
    await connectRunStream(
      page,
      `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    );
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const retry = page.getByRole("button", options);
    await retry.click();
    const stop = page.getByRole("button", {
      name: "Stop current work",
      exact: true,
    });
    await expect(stop).toBeVisible();
    await expect(retry).toHaveCount(0);
    await expect(page.getByTestId("model-failure")).toBeFocused();
    const answer = { type: "ai", id: "answer", content: "At two." };
    messages.push(copy, answer);
    response.end(frame("values", { messages }) + frame("end", {}));
    await expect(stop).toHaveCount(0);
    await expect(page.getByText(answer.content)).toBeVisible();
    await expect(page.getByTestId("model-failure")).toBeFocused();
  } finally {
    server.closeAllConnections();
    server.close();
  }
});
