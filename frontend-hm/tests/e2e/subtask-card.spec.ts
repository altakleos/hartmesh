import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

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

const STOPPED_TASK_PROMPT =
  "Investigate why the stopped subtask card should not remain running after reload.";
const LONG_TASK_PROMPT =
  "你的任务：分析 bytedance/deer-flow 前端核心线程同步文件 `frontend/src/core/threads/hooks.ts`（约 108KB），提取其消息流同步机制的关键信息。背景：用户在 DeerFlow 前端发现子代理任务卡片标题过长，需要确认截断行为。请重点关注消息合并、流式节流与本地排序逻辑，并输出结构化结论。";
const LONG_RUNNING_STATUS =
  "Writing the quarterly infrastructure cost breakdown report to workspace/reports/q3-infra-cost-breakdown-final-v2.md";
const LONG_TASK_USER_TEXT =
  "Analyze the thread sync hooks and report how the subtask card renders.";

const stoppedSubtaskMessages = [
  {
    type: "human",
    id: "msg-human-stopped-subtask",
    content: [
      {
        type: "text",
        text: "Start a subtask and then stop before the task tool returns.",
      },
    ],
  },
  {
    type: "ai",
    id: "msg-ai-stopped-subtask",
    content: "",
    additional_kwargs: {},
    response_metadata: {},
    tool_calls: [
      {
        id: "call-stopped-subtask",
        name: "task",
        args: {
          subagent_type: "general-purpose",
          prompt: STOPPED_TASK_PROMPT,
        },
        type: "tool_call",
      },
    ],
    invalid_tool_calls: [],
  },
];

const longSubtaskThread = {
  thread_id: MOCK_THREAD_ID,
  title: "Long subtask title",
  updated_at: "2026-06-18T12:00:00Z",
  messages: [
    {
      // Reuse the stopped test's message *shape* only: its human text narrates
      // the stop scenario, which none of the long-title tests exercise.
      ...stoppedSubtaskMessages[0],
      id: "msg-human-long-subtask",
      content: [{ type: "text", text: LONG_TASK_USER_TEXT }],
    },
    {
      ...stoppedSubtaskMessages[1],
      id: "msg-ai-long-subtask",
      tool_calls: [
        {
          id: "call-long-subtask",
          name: "task",
          args: {
            subagent_type: "general-purpose",
            prompt: LONG_TASK_PROMPT,
          },
          type: "tool_call",
        },
      ],
    },
  ],
};

async function expectSingleLineEllipsis(title: Locator) {
  await expect(title).toHaveClass(/truncate/);

  const metrics = await title.evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth,
    height: el.getBoundingClientRect().height,
  }));
  expect(metrics.scrollWidth).toBeGreaterThan(metrics.clientWidth);
  // A pixel budget instead of `parseFloat(lineHeight)`: the `normal` keyword
  // parses to NaN and fails with an opaque "Received NaN" rather than pointing
  // at the layout. One line of `text-sm` is 20px; 32px leaves slack without
  // admitting a wrapped second line.
  expect(metrics.height).toBeLessThanOrEqual(32);
}

/**
 * SSE server that emits one `values` frame carrying an unresolved `task` tool
 * call and then holds the connection open, keeping `thread.isLoading` true so
 * the subtask card renders its running (shimmer) branch. Closed via
 * `closeAllConnections` in test teardown.
 */
async function startRunningSubtaskStream(
  later?: (messages: unknown[]) => { event: string; data: unknown }[],
) {
  const aiMessage = {
    type: "ai",
    id: "msg-ai-running-subtask",
    content: "",
    additional_kwargs: {},
    response_metadata: {},
    tool_calls: [
      {
        id: "call-running-subtask",
        name: "task",
        args: {
          subagent_type: "general-purpose",
          prompt: LONG_TASK_PROMPT,
        },
        type: "tool_call",
      },
    ],
    invalid_tool_calls: [],
  };
  const server = createServer((request, response) => {
    if (!acceptStreamRequest(request, response)) return;
    let body = "";
    request.on("data", (chunk: Buffer) => {
      body += chunk.toString();
    });
    request.on("end", () => {
      let inputMessages: unknown[] = [];
      let bodyThreadId: string | undefined;
      try {
        const parsed = JSON.parse(body) as {
          input?: { messages?: unknown[] };
          thread_id?: string;
        };
        inputMessages = parsed.input?.messages ?? [];
        bodyThreadId = parsed.thread_id;
      } catch {
        inputMessages = [];
      }
      const threadId =
        /\/threads\/([^/]+)\/runs\/stream/.exec(request.url ?? "")?.[1] ??
        bodyThreadId ??
        MOCK_THREAD_ID;
      const frames = [
        {
          event: "metadata",
          data: { run_id: MOCK_RUN_ID, thread_id: threadId },
        },
        {
          event: "values",
          data: { messages: [...inputMessages, aiMessage] },
        },
        {
          // A `task_running` step whose last tool call carries a long
          // description: the collapsed header's status pill renders it via
          // `explainLastToolCall`, growing the right-hand cluster past the
          // width of a narrow card.
          event: "custom",
          data: {
            type: "task_running",
            task_id: "call-running-subtask",
            message: {
              type: "ai",
              id: "msg-ai-running-subtask-step",
              content: "",
              additional_kwargs: {},
              response_metadata: {},
              tool_calls: [
                {
                  id: "call-running-subtask-step",
                  name: "write_file",
                  args: { description: LONG_RUNNING_STATUS },
                  type: "tool_call",
                },
              ],
              invalid_tool_calls: [],
            },
            message_index: 1,
          },
        },
        ...(later?.([...inputMessages, aiMessage]) ?? []),
      ]
        .map(
          (event) =>
            `event: ${event.event}\ndata: ${JSON.stringify(event.data)}\n\n`,
        )
        .join("");
      response.writeHead(200, {
        "Cache-Control": "no-cache",
        // The Gateway names the run here, before any event. The new-chat
        // cases leave it out: the mock would answer with unrelated history.
        ...(later && {
          "Content-Location": `/api/threads/${threadId}/runs/${MOCK_RUN_ID}`,
        }),
        "Content-Type": "text/event-stream",
      });
      // Send enough data for the browser to start consuming a held-open stream.
      response.write(`: ${" ".repeat(4096)}\n\n${frames}`);
    });
  });

  await new Promise<void>((resolve, reject) => {
    const handleError = (error: Error) => reject(error);
    server.once("error", handleError);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", handleError);
      resolve();
    });
  });

  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/runs/stream`,
    async close() {
      server.closeAllConnections();
      await new Promise<void>((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
      });
    },
  };
}

/** Send stays disabled, and Enter does nothing, until the models are known. */
async function sendWithEnter(page: Page, text: string) {
  const textarea = page.getByPlaceholder("Type your message");
  await expect(textarea).toBeVisible({ timeout: 15_000 });
  await textarea.fill(text);
  await expect(
    page.getByRole("button", { name: "Send", exact: true }),
  ).toBeEnabled({ timeout: 15_000 });
  await textarea.press("Enter");
}

test.describe("Subtask card", () => {
  test("shows failed after a stopped task thread is reloaded", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Stopped subtask",
          updated_at: "2026-06-18T12:00:00Z",
          messages: stoppedSubtaskMessages,
        },
      ],
    });

    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await page.reload();

    await expect(page.getByText(STOPPED_TASK_PROMPT)).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText("Subtask failed")).toBeVisible();
    await expect(page.getByText("Running subtask")).toHaveCount(0);
  });
  test("truncates a long task title to a single line", async ({ page }) => {
    mockLangGraphAPI(page, {
      threads: [longSubtaskThread],
    });

    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await page.reload();

    const title = page.getByTitle(LONG_TASK_PROMPT, { exact: true });
    await expect(title).toBeVisible({ timeout: 15_000 });
    await expectSingleLineEllipsis(title);
  });
  test(
    "keeps the header inside the card on a 375px viewport",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 800 });
      mockLangGraphAPI(page, {
        threads: [longSubtaskThread],
      });

      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await page.reload();

      const title = page.getByTitle(LONG_TASK_PROMPT, { exact: true });
      await expect(title).toBeVisible({ timeout: 15_000 });

      // The status cluster is shrinkable (`min-w-0`, per-item `truncate`), so a
      // narrow card ellipsizes the cluster instead of collapsing the title to
      // zero width and overflowing the row.
      const row = title.locator(
        "xpath=ancestor::div[contains(@class,'justify-between')][1]",
      );
      const rowMetrics = await row.evaluate((el) => ({
        scrollWidth: el.scrollWidth,
        clientWidth: el.clientWidth,
      }));
      expect(rowMetrics.scrollWidth).toBeLessThanOrEqual(
        rowMetrics.clientWidth,
      );
      await expectSingleLineEllipsis(title);
    },
  );
  test("truncates a running task title with the shimmer inline", async ({
    page,
  }) => {
    const streamServer = await startRunningSubtaskStream();
    mockLangGraphAPI(page);
    await connectRunStream(page, streamServer.url);

    try {
      await page.goto("/workspace/chats/new");
      await sendWithEnter(page, "Run a subtask with a long title");

      const title = page.getByTitle(LONG_TASK_PROMPT, { exact: true });
      await expect(title).toBeVisible({ timeout: 15_000 });

      // The shimmer must stay one inline text run inside the truncating span:
      // `as="span"` avoids nesting the component's default <p>, and
      // `className="inline"` overrides its `inline-block` so the parent span's
      // nowrap/ellipsis still apply.
      const shimmer = title.locator("span").first();
      await expect(shimmer).toHaveCSS("display", "inline");
      await expectSingleLineEllipsis(title);
    } finally {
      await streamServer.close();
    }
  });
  test(
    "keeps a running card inside the row on a 375px viewport",
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 800 });
      const streamServer = await startRunningSubtaskStream();
      mockLangGraphAPI(page);
      await connectRunStream(page, streamServer.url);

      try {
        await page.goto("/workspace/chats/new");
        await sendWithEnter(page, "Run a subtask with a long status");

        // The long `task_running` status pushes the right-hand cluster's
        // max-content past the card width. The cluster must absorb that by
        // ellipsizing (`min-w-0` on both wrappers + per-item `truncate`), not by
        // pinning its width with `shrink-0` and overflowing the row; the title's
        // `min-w-24` floor keeps it visible instead of collapsing to zero.
        const status = page.getByText(LONG_RUNNING_STATUS, { exact: true });
        await expect(status).toBeVisible({ timeout: 15_000 });
        const title = page.getByTitle(LONG_TASK_PROMPT, { exact: true });
        await expect(title).toBeVisible({ timeout: 15_000 });
        await expectSingleLineEllipsis(title);
        const pill = status.locator("xpath=..");
        const row = status.locator(
          "xpath=ancestor::div[contains(@class,'justify-between')][1]",
        );
        const metrics = await row.evaluate((el) => ({
          scrollWidth: el.scrollWidth,
          clientWidth: el.clientWidth,
        }));
        expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth);

        const pillMetrics = await pill.evaluate((el) => ({
          scrollWidth: el.scrollWidth,
          clientWidth: el.clientWidth,
        }));
        expect(pillMetrics.scrollWidth).toBeGreaterThan(
          pillMetrics.clientWidth,
        );
      } finally {
        await streamServer.close();
      }
    },
  );
});

test("a streamed subtask keeps its steps while the reply goes on @phone", async ({
  page,
}) => {
  // Streamed messages name no run until history is read again.
  const streamServer = await startRunningSubtaskStream((messages) => [
    {
      event: "custom",
      data: {
        type: "task_running",
        task_id: "call-running-subtask",
        message: { type: "tool", id: "step", name: "read_file", content: "ok" },
        message_index: 2,
      },
    },
    {
      event: "values",
      data: {
        messages: [
          ...messages,
          {
            type: "tool",
            id: "msg-running-result",
            name: "task",
            tool_call_id: "call-running-subtask",
            content: "Report checked.",
            additional_kwargs: {
              subagent_status: "completed",
              subagent_result_brief: "Report checked.",
            },
          },
          { type: "ai", id: "msg-answer", content: "Writing the summary now." },
        ],
      },
    },
  ]);
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Report check", messages: [] },
    ],
  });
  await connectRunStream(page, streamServer.url);
  try {
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await sendWithEnter(page, "Check the report");
    const log = page.getByRole("log");
    await expect(log.getByText("Writing the summary now.")).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toBeVisible();
    const card = log.locator('[data-theme-part="card"]');
    await card.getByRole("button").first().click();
    await expect(card.getByText("read_file")).toBeVisible();
    await expect(card.getByText("Report checked.")).toBeVisible();
  } finally {
    await streamServer.close();
  }
});

test("keeps an interrupted subtask and its unmet goal readable after reload @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    features: { technicalScreens: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipt check",
        goal: {
          objective: "Match the receipts",
          status: "active",
          continuation_count: 1,
          max_continuations: 8,
          last_evaluation: {
            satisfied: false,
            blocker: "run_failed",
            stand_down_reason: "model_stream_interrupted",
            reason:
              "The model's reply was interrupted before its tool calls could run.",
          },
        },
        messages: [
          ...stoppedSubtaskMessages,
          {
            type: "tool",
            id: "msg-partial-result",
            name: "task",
            tool_call_id: "call-stopped-subtask",
            content: "One receipt matched.",
            additional_kwargs: {
              subagent_status: "completed",
              subagent_stop_reason: "model_stream_interrupted",
              subagent_model_name: "Model with a long label",
              subagent_token_usage: {
                input_tokens: 12340,
                output_tokens: 5,
                total_tokens: 12345,
              },
              subagent_result_brief:
                "One receipt matched.\n\nThis reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
            },
          },
        ],
      },
    ],
  });
  await page.route("**/api/models", (route) =>
    route.fulfill({
      json: {
        models: [{ name: "fixture", display_name: "Example" }],
        token_usage: { enabled: true },
      },
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.reload();
  await expect(page.getByText("1 subtask", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Executing subtask", { exact: true }),
  ).toHaveCount(0);
  const card = page.getByRole("button", { name: /Interrupted/ });
  await expect(card).toBeVisible();
  const label = card.getByText("Interrupted", { exact: true });
  const compact = page.viewportSize()!.width < 480;
  if (compact) {
    await expect(card.getByText("Model with a long label")).toBeHidden();
  }
  await expect(label).toBeVisible();
  expect(
    await label.evaluate(
      (el) =>
        el.scrollWidth <= el.clientWidth &&
        el.parentElement!.scrollWidth <= el.parentElement!.clientWidth,
    ),
  ).toBe(true);
  await card.focus();
  await page.keyboard.press("Enter");
  if (compact) {
    await expect(
      page.getByText(/Model with a long label.*12.3K Tokens/),
    ).toBeVisible();
  }
  await expect(page.getByText(/Its planned actions/)).toHaveCount(0);
  await expect(
    page.getByText("One receipt matched.", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Subtask completed")).toHaveCount(0);
  await expect(
    page.getByText(
      "Goal not met. The last reply was interrupted before its actions could run.",
    ),
  ).toBeVisible();
  await expect(page.getByText("Continuing 1/8")).toHaveCount(0);
});

test("shows an interrupted partial after failure even without step history @phone", async ({
  page,
}) => {
  const receiptId = "R".repeat(130);
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipt check",
        messages: [
          ...stoppedSubtaskMessages,
          {
            type: "tool",
            id: "msg-failed-result",
            name: "task",
            tool_call_id: "call-stopped-subtask",
            content: "Task failed (capped: model reply interrupted).",
            additional_kwargs: {
              subagent_status: "failed",
              subagent_stop_reason: "model_stream_interrupted",
              subagent_error: "Task failed.",
              subagent_result_brief: `One receipt matched.\n\n${receiptId}\n\n${"Checking dates. ".repeat(100)}`,
            },
          },
        ],
      },
    ],
  });
  await page.route("**/api/threads/*/runs/*/events?*", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.reload();
  const card = page.getByRole("button", { name: STOPPED_TASK_PROMPT });
  await card.press("Enter");
  await expect(
    page.getByText(/The actions in that reply did not run/),
  ).toBeVisible();
  await expect(
    page.getByText("One receipt matched.", { exact: true }),
  ).toBeVisible();
  const identifier = page.getByText(receiptId, { exact: true });
  await expect(identifier).toBeVisible();
  expect(
    await identifier.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBe(true);
  // The expanded result must not push the focused control offscreen.
  await expect(card).toBeFocused();
  await expect(card).toBeInViewport({ ratio: 1 });
  await expect(
    page.getByText(/The actions in that reply did not run/),
  ).toBeInViewport({ ratio: 1 });
  await expect(page.getByText("Task failed.", { exact: true })).toBeVisible();
  await expect(page.getByText("Subtask completed")).toHaveCount(0);
});

test("reused call ids keep interrupted results with their original subtasks @phone", async ({
  page,
}) => {
  function turn(run_id: string, prompt: string, partial?: string) {
    return [
      { type: "human", id: run_id + "-human", run_id, content: prompt },
      {
        type: "ai",
        id: run_id + "-ai",
        run_id,
        content: "",
        tool_calls: [
          { name: "task", id: "check", args: { prompt }, type: "tool_call" },
        ],
      },
      {
        type: "tool",
        id: run_id + "-result",
        run_id,
        name: "task",
        tool_call_id: "check",
        content: "Task timed out.",
        additional_kwargs: {
          subagent_status: "timed_out",
          subagent_stop_reason: "model_stream_interrupted",
          subagent_result_brief: partial,
        },
      },
    ];
  }
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipts",
        messages: [
          ...turn("one", "Check receipts", "One receipt matched."),
          ...turn("two", "Check budget"),
        ],
      },
    ],
  });
  await page.route("**/api/threads/*/runs/*/events?*", (route) => {
    const url = new URL(route.request().url());
    const text = url.pathname.endsWith("/one/events")
      ? "Receipt step"
      : "Budget step";
    return route.fulfill({
      json: [
        {
          event_type: "subagent.step",
          content: {
            task_id: url.searchParams.get("task_id"),
            message_index: 1,
            kind: "ai",
            text,
          },
        },
      ],
    });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.reload();
  const first = page.getByRole("button", {
    name: /Check receipts.*Interrupted/,
  });
  const second = page.getByRole("button", {
    name: /Check budget.*Interrupted/,
  });
  const partial = page.getByText("One receipt matched.", { exact: true });
  await expect(first).toHaveCount(1);
  await second.click();
  await expect(page.getByText("Budget step")).toHaveCount(1);
  await expect(partial).toHaveCount(0);
  await first.click();
  await expect(page.getByText("Receipt step")).toHaveCount(1);
  await expect(page.getByText("Budget step")).toHaveCount(1);
  await expect(partial).toHaveCount(1);
});

test("one run that reuses a call id keeps each subtask to its own result @phone", async ({
  page,
}) => {
  function subtask(
    id: string,
    prompt: string,
    brief: string,
    tokens: number,
    status: object,
  ) {
    return [
      {
        type: "ai",
        id,
        content: "",
        tool_calls: [
          { name: "task", id: "check", args: { prompt }, type: "tool_call" },
        ],
      },
      {
        type: "tool",
        id: id + "-result",
        name: "task",
        tool_call_id: "check",
        content: brief,
        additional_kwargs: {
          ...status,
          subagent_result_brief: brief,
          subagent_token_usage: {
            input_tokens: tokens - 5,
            output_tokens: 5,
            total_tokens: tokens,
          },
        },
      },
    ];
  }
  mockLangGraphAPI(page, {
    features: { technicalScreens: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipts",
        messages: [
          { type: "human", id: "start", content: "Check my records" },
          ...subtask("one", "Check receipts", "One receipt matched.", 20, {
            subagent_status: "failed",
            subagent_stop_reason: "model_stream_interrupted",
          }),
          ...subtask("two", "Check budget", "The budget adds up.", 50, {
            subagent_status: "completed",
          }),
        ],
      },
    ],
  });
  await page.route("**/api/models", (route) =>
    route.fulfill({
      json: {
        models: [{ name: "fixture", display_name: "Example" }],
        token_usage: { enabled: true },
      },
    }),
  );
  // The step history is read by run and call id, so it holds both timelines.
  let stepReads = 0;
  await page.route("**/api/threads/*/runs/*/events?*", (route) => {
    stepReads++;
    return route.fulfill({
      json: ["receipt_step", "budget_step"].flatMap((tool_name) => [
        { event_type: "subagent.start", content: { task_id: "check" } },
        {
          event_type: "subagent.step",
          content: {
            task_id: "check",
            message_index: 1,
            kind: "tool",
            text: "",
            tool_name,
          },
        },
      ]),
    });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.reload();

  const cards = page.locator('[data-theme-part="card"]');
  const first = cards.filter({ hasText: "Check receipts" });
  const second = cards.filter({ hasText: "Check budget" });
  await first.getByRole("button").first().click();
  await second.getByRole("button").first().click();
  await expect(first.getByText("One receipt matched.")).toBeVisible();
  await expect(second.getByText("The budget adds up.")).toBeVisible();
  await expect(first).not.toContainText("The budget adds up.");
  await expect(second).not.toContainText("One receipt matched.");
  await expect(cards.locator(".animate-spin")).toHaveCount(0);
  await expect(page.getByText(/(receipt|budget)_step/)).toHaveCount(0);

  await first.getByRole("button").first().click();
  await second.getByRole("button").first().click();
  await expect(second.getByText("50 Tokens")).toBeVisible();
  await expect(first.getByText("50 Tokens")).toHaveCount(0);
  await expect(first.getByText("20 Tokens").first()).toBeAttached();
  expect(stepReads).toBe(0);
});

test("a result saved after a sent instruction stays with its subtask as pages load @phone", async ({
  page,
}) => {
  const input = { run_input_id: "input-1", run_input_source: "user" };
  const receipt = {
    type: "tool",
    id: "result",
    name: "task",
    tool_call_id: "check",
    content: "The subtask is still running.",
    additional_kwargs: { subagent_pending: true, run_id: MOCK_RUN_ID },
  };
  const feed = [
    { type: "human", id: "start", content: "Check the receipts" },
    {
      type: "ai",
      id: "dispatch",
      content: "",
      tool_calls: [
        { name: "task", id: "check", args: { prompt: "Match receipts" } },
      ],
    },
    receipt,
    {
      type: "human",
      id: "steer",
      content: "Check the dates too",
      additional_kwargs: { ...input, run_id: MOCK_RUN_ID },
    },
    {
      type: "ai",
      id: "search",
      content: "",
      tool_calls: [{ name: "read_file", id: "dates", args: {} }],
    },
    { type: "tool", id: "dates", tool_call_id: "dates", content: "ok" },
    {
      ...receipt,
      content: "Task failed.",
      additional_kwargs: {
        subagent_status: "failed",
        subagent_stop_reason: "model_stream_interrupted",
        subagent_result_brief: "One receipt matched.",
      },
    },
    { type: "ai", id: "answer", content: "The dates are right." },
  ];
  const rows = feed.map((content, index) => ({
    run_id: MOCK_RUN_ID,
    seq: index + 1,
    content,
    metadata: { caller: "lead_agent" },
    created_at: `2026-01-01T00:00:0${index}Z`,
  }));
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipts",
        // The saved state keeps the receipt. Only the feed has the result.
        messages: rows
          .filter((row) => row.seq !== 7)
          .map(({ content, seq }) => ({
            ...content,
            ...(content.type === "ai" ? { run_id: MOCK_RUN_ID } : {}),
            additional_kwargs: {
              ...("additional_kwargs" in content
                ? content.additional_kwargs
                : {}),
              deerflow_seq: seq,
            },
          })),
      },
    ],
  });
  // The newest page starts at the instruction. Older pages wait their turn.
  const older = [2, 1].map((from) => {
    let release!: () => void;
    const ready = new Promise<void>((resolve) => (release = resolve));
    return { from, ready, release };
  });
  await page.route("**/api/threads/*/messages/page*", async (route) => {
    const before = new URL(route.request().url()).searchParams.get(
      "before_seq",
    );
    const end = before === null ? rows.length + 1 : Number(before);
    const held = older.find(({ from }) => from < end && end < 5);
    if (held) await held.ready;
    const from = held?.from ?? 4;
    await route.fulfill({
      json: {
        data: rows.filter(({ seq }) => seq >= from && seq < end),
        has_more: from > 1,
        next_before_seq: from > 1 ? from : null,
      },
    });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);

  const log = page.getByRole("log");
  const card = log.getByRole("button", { name: /Match receipts.*Interrupted/ });
  const expectOrder = async () => {
    await expect(card).toHaveCount(1);
    await expect(log.getByText("The dates are right.")).toBeVisible();
    const text = await log.innerText();
    const order = [
      "Check the receipts",
      "Match receipts",
      "Check the dates too",
      "The dates are right.",
    ].map((part) => text.indexOf(part));
    expect(order).not.toContain(-1);
    expect(order).toEqual([...order].sort((a, b) => a - b));
  };
  await expectOrder();
  for (const { from, release } of older) {
    const loaded = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname.endsWith("/messages/page") &&
        url.searchParams.get("before_seq") === (from === 2 ? "4" : "2")
      );
    });
    release();
    const scroller = log.locator(":scope > div").first();
    await scroller.dispatchEvent("wheel", { deltaY: -1_000 });
    await scroller.evaluate((element) => {
      element.scrollTop = 0;
      element.dispatchEvent(new Event("scroll"));
    });
    await (await loaded).finished();
    await expectOrder();
  }
  await card.click();
  await expect(log.getByText("One receipt matched.")).toBeVisible();
});
