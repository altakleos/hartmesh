import { readFile } from "node:fs/promises";

import { expect, test, type Page, type Route } from "@playwright/test";
import { unzipSync } from "fflate";

import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_THREAD_ID,
  MOCK_THREAD_ID_2,
} from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const question = {
  type: "human",
  id: "order-question",
  content: "Check the shelf counts.",
};
const answer = {
  type: "ai",
  id: "order-answer",
  content: "Two shelves require new stock.",
};
const files = [
  "/mnt/user-data/outputs/stock.xlsx",
  "/mnt/user-data/outputs/notes.md",
];
const table = [
  "| Item | Category | Shelf | Quantity | Reorder point | Delivery date |",
  "| --- | --- | --- | --- | --- | --- |",
  "| Flexible coupling | Hardware | A12 | 3 | 12 | Wednesday |",
  "| Precision washer | Hardware | B7 | 5 | 30 | Monday |",
].join("\n");
const runId = "00000000-0000-0000-0000-000000000027";
const messagesPath = `**/api/threads/${MOCK_THREAD_ID}/messages/page**`;
const streamPath = `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`;

function seed(
  page: Page,
  messages: unknown[] = [question, answer],
  runInputs = false,
) {
  mockLangGraphAPI(page, {
    features: { runInputs },
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Stock count", messages }],
  });
}

async function openReplyMenu(page: Page) {
  await page
    .getByTestId("latest-reply-actions")
    .getByRole("button", { name: "More", exact: true })
    .click();
  return page.getByRole("dialog", { name: "This reply", exact: true });
}

function prepareAgain(page: Page, received: (messageId?: string) => void) {
  return page.route(
    `**/api/threads/${MOCK_THREAD_ID}/runs/regenerate/prepare`,
    (route) => {
      const body = route.request().postDataJSON() as { message_id?: string };
      received(body.message_id);
      return route.fulfill({
        json: {
          input: { messages: [question] },
          checkpoint: {
            checkpoint_id: "prior-checkpoint",
            checkpoint_ns: "",
            checkpoint_map: null,
          },
          metadata: { regenerate_from_message_id: answer.id },
          target_run_id: runId,
        },
      });
    },
  );
}

test("@phone the latest reply exposes Copy, repeat, edit, and branch without hover", async ({
  page,
}) => {
  seed(page);
  let repeated: string | undefined;
  let regenerated = false;
  const newAnswer = {
    type: "ai",
    id: "repeated-reply",
    content: "I counted both shelves again.",
  };
  await prepareAgain(page, (messageId) => {
    repeated = messageId;
  });
  await page.route(messagesPath, (route) => {
    if (!regenerated) return route.fallback();
    return route.fulfill({
      json: {
        has_more: false,
        next_before_seq: null,
        data: [question, newAnswer].map((content, i) => ({
          content,
          seq: i + 1,
          run_id: "repeated-run",
          metadata: {},
          created_at: "2026-02-01T12:00:00Z",
        })),
      },
    });
  });
  await page.route(streamPath, (route) => {
    regenerated = true;
    return handleRunStream(route, {}, [question], {
      responseMessage: newAnswer,
    });
  });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (text: string) =>
          sessionStorage.setItem("copied-text", text),
      },
    });
  });
  await page.goto(chat);
  const actions = page.getByTestId("latest-reply-actions");
  await expect(
    actions.getByRole("button", { name: "Copy", exact: true }),
  ).toBeVisible();
  await expect(
    actions.getByRole("button", { name: "More", exact: true }),
  ).toBeVisible();
  await actions.getByRole("button", { name: "Copy", exact: true }).click();
  await expect(page.getByText("Copied.", { exact: true })).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => sessionStorage.getItem("copied-text")))
    .toBe(answer.content);
  const menu = await openReplyMenu(page);
  await expect(
    menu.getByText("Writes a new reply to the same message"),
  ).toBeVisible();
  await menu
    .getByRole("button", { name: /Edit my message and ask again/ })
    .click();
  await expect(
    page.getByRole("textbox", { name: "Edit my message and ask again" }),
  ).toHaveValue(question.content);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await openReplyMenu(page);
  await menu.getByRole("button", { name: /Branch conversation/ }).click();
  await expect(page).toHaveURL(
    new RegExp(`/workspace/chats/${MOCK_THREAD_ID_2}$`),
  );
  await page.goBack();
  await expect(page).toHaveURL(
    new RegExp(`/workspace/chats/${MOCK_THREAD_ID}$`),
  );
  await expect(menu).toHaveCount(0);
  await openReplyMenu(page);
  await menu
    .getByRole("button", { name: /Ask again/ })
    .first()
    .click();
  await expect.poll(() => repeated).toBe(answer.id);
  await expect(page.getByText("I counted both shelves again.")).toBeVisible();
});

test("@phone a six-column table keeps its first column and tells keyboard users how to scroll", async ({
  page,
}) => {
  seed(page, [question, { ...answer, content: table }]);
  await page.goto(chat);
  const region = page.getByRole("region", {
    name: /Table: Item, Category, Shelf, Quantity, Reorder point, Delivery date. Scroll sideways for more columns./,
  });
  await expect(region).toHaveAttribute("tabindex", "0");
  await expect(
    page.getByText("More columns to the right. Scroll the table sideways."),
  ).toBeVisible();
  const first = region.getByRole("columnheader", { name: "Item", exact: true });
  await region.focus();
  await expect(region).toBeFocused();
  const position = (await first.boundingBox())!.x;
  await region.evaluate((element) => {
    element.scrollLeft = element.scrollWidth;
  });
  await expect(page.getByText("End of the table.")).toBeVisible();
  expect(
    Math.abs((await first.boundingBox())!.x - position),
  ).toBeLessThanOrEqual(1);
});

test("@phone the steps fit on one line and the jump button clears a wide table", async ({
  page,
}) => {
  const calls = [
    { name: "read_file", id: "read", args: { path: "/inventory.csv" } },
    { name: "write_file", id: "write-csv", args: { path: "/restock.csv" } },
    { name: "write_file", id: "write-note", args: { path: "/note.md" } },
  ];
  const tallTable = [
    table,
    ...Array.from(
      { length: 12 },
      (_, index) =>
        `| Stock item ${index + 3} | Hardware | A12 | 3 | 12 | Wednesday |`,
    ),
  ].join("\n");
  seed(page, [
    question,
    { type: "ai", id: "work", content: "", tool_calls: calls },
    ...calls.map(({ name, id }) => ({
      type: "tool",
      name,
      id: `${id}-result`,
      tool_call_id: id,
      content: "Done",
    })),
    { ...answer, content: tallTable },
  ]);
  await page.goto(chat);
  const transcript = page.getByRole("region", {
    name: "Conversation",
    exact: true,
  });
  const steps = transcript.getByRole("button", {
    name: "Read 1 file and made 2 · Show the steps",
  });
  await expect(page.getByTestId("latest-reply-actions")).toBeInViewport();
  await transcript.evaluate((element) => {
    const scroller = element.parentElement!;
    scroller.dispatchEvent(new WheelEvent("wheel", { deltaY: -500 }));
    scroller.scrollTo({ top: 0, behavior: "instant" });
  });
  await expect(steps).toBeInViewport();
  const lines = await steps.locator("span").evaluate((label) => {
    const text = document.createRange();
    text.selectNodeContents(label);
    return text.getClientRects().length;
  });
  expect(lines).toBe(1);
  const jump = page.getByRole("button", { name: "Scroll to bottom" });
  await expect(jump).toBeVisible();
  const scroller = await transcript.evaluate(
    (element) => element.parentElement!.getBoundingClientRect().bottom,
  );
  expect((await jump.boundingBox())!.y).toBeGreaterThanOrEqual(scroller - 1);
  await jump.click();
  await expect(jump).toHaveCount(0);
});

test("@phone two returned files have named keyboard stops and download together", async ({
  page,
}) => {
  seed(page, [
    question,
    answer,
    {
      type: "ai",
      id: "present-stock",
      content: "",
      tool_calls: [
        { name: "present_files", id: "files", args: { filepaths: files } },
      ],
    },
  ]);
  for (const path of files) {
    const name = path.split("/").at(-1)!;
    await page.context().route(`**/artifacts${path}?download=true`, (route) =>
      route.fulfill({
        body: name,
        headers: { "Content-Disposition": `attachment; filename="${name}"` },
      }),
    );
  }
  await page.goto(chat);
  const stock = page.getByRole("button", {
    name: "Open stock.xlsx, Excel spreadsheet",
  });
  await stock.focus();
  await expect(stock).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Download stock.xlsx" }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Open notes.md, Text document" }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Download notes.md" }),
  ).toBeFocused();
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download both files" }).click();
  const archive = await downloaded;
  expect(archive.suggestedFilename()).toBe("returned-files.zip");
  const documents = unzipSync(await readFile(await archive.path()));
  expect(Object.keys(documents).sort()).toEqual(["notes.md", "stock.xlsx"]);
  for (const [name, bytes] of Object.entries(documents)) {
    expect(Buffer.from(bytes).toString()).toBe(name);
  }
});

test("@phone step details keep commands and internal paths behind each step", async ({
  page,
}) => {
  const path = "/mnt/user-data/uploads/stock.csv";
  const command = "wc -l stock.csv";
  seed(page, [
    question,
    {
      type: "ai",
      id: "tools",
      content: "",
      tool_calls: [
        {
          name: "read_file",
          id: "read-inventory",
          args: { path, description: "Read the stock counts" },
        },
        { name: "bash", id: "count-rows", args: { command } },
      ],
    },
    {
      type: "tool",
      id: "read-result",
      name: "read_file",
      content: "2 rows",
      tool_call_id: "read-inventory",
    },
    {
      type: "tool",
      id: "count-result",
      name: "bash",
      content: "2",
      tool_call_id: "count-rows",
    },
    answer,
  ]);
  await page.goto(chat);
  await page.getByRole("button", { name: /2 steps · Show the steps/ }).click();
  await expect(page.getByText(path, { exact: true })).toBeHidden();
  await expect(page.getByText(command, { exact: true })).toBeHidden();
  await page
    .locator("summary")
    .filter({ hasText: "Read the stock counts" })
    .click();
  await expect(page.getByText(path, { exact: true })).toBeVisible();
  await expect(page.getByText(command, { exact: true })).toBeHidden();
  await page.locator("summary").filter({ hasText: "Ran a command" }).click();
  await expect(page.getByText(command, { exact: true })).toBeVisible();
});

function currentRun(status: string) {
  return {
    run_id: runId,
    thread_id: MOCK_THREAD_ID,
    status,
    assistant_id: "lead_agent",
    metadata: {},
    kwargs: {},
    created_at: new Date().toISOString(),
  };
}

async function startActiveReply(page: Page, state: () => string) {
  seed(page, [question, { ...answer, run_id: runId }], true);
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
    route.fulfill({
      json: { items: [], active_run_id: state() === "running" ? runId : null },
    }),
  );
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}/runs`, (route) =>
    route.fulfill({ json: [currentRun(state())] }),
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}`,
    (route) => route.fulfill({ json: currentRun(state()) }),
  );
}

test("@phone a stopped reply stays marked through more sends and can be asked again", async ({
  page,
}) => {
  let stopped = false;
  let repeated: string | undefined;
  await startActiveReply(page, () => (stopped ? "interrupted" : "running"));
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}/stream**`,
    () => undefined,
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}/cancel**`,
    (route) => {
      stopped = true;
      return route.fulfill({ status: 204 });
    },
  );
  await prepareAgain(page, (messageId) => {
    repeated = messageId;
  });
  let sent = 0;
  const later: unknown[] = [question, answer];
  await page.route(messagesPath, (route) =>
    route.fulfill({
      json: {
        has_more: false,
        next_before_seq: null,
        data: later.map((content, i) => ({
          content,
          seq: i + 1,
          run_id: i < 2 && sent < 3 ? runId : "later-run",
          metadata: { caller: "lead_agent" },
          created_at: "2026-02-01T12:00:00Z",
        })),
      },
    }),
  );
  await page.route(streamPath, (route) => {
    sent += 1;
    const responseMessage = {
      type: "ai",
      id: `reply-${sent}`,
      content: `Count recorded ${sent}.`,
    };
    const input =
      (route.request().postDataJSON() as { input?: { messages?: unknown[] } })
        .input?.messages ?? [];
    const pending = sent < 3 ? [...later, ...input] : [question];
    if (sent < 3) later.push(...input, responseMessage);
    else later.splice(0, later.length, question, responseMessage);
    return handleRunStream(route, {}, pending, { responseMessage });
  });

  await page.goto(chat);
  await expect(page.getByText(answer.content)).toBeVisible();
  await page
    .getByRole("button", { name: "Stop current work", exact: true })
    .click();
  const stoppedNotice = page
    .getByRole("status")
    .filter({ hasText: "You stopped this reply." });
  await expect(stoppedNotice).toContainText("It is not complete.");
  await expect(page.getByText(/Completed in/)).toHaveCount(0);
  for (const number of [1, 2]) {
    await page
      .getByRole("textbox", { name: "Message", exact: true })
      .fill(`Record delivery ${number}`);
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.getByText(`Count recorded ${number}.`)).toBeVisible();
    await expect(stoppedNotice).toBeVisible();
  }
  // Return to a fresh instance of the stopped state to exercise replay of the
  // latest reply. Older replies retain their explanatory block.
  later.splice(0, later.length, question, {
    ...answer,
    additional_kwargs: { turn_outcome: "stopped" },
  });
  await page.reload();
  await stoppedNotice.getByRole("button", { name: "Ask again" }).click();
  await expect.poll(() => repeated).toBe(answer.id);
  await expect(page.getByText("Count recorded 3.")).toBeVisible();
});

for (const recovers of [true, false]) {
  test(`@phone an interrupted connection ${recovers ? "recovers the reply" : "keeps its explanation"}`, async ({
    page,
  }) => {
    let status = "running";
    let attempt = 0;
    let disconnect!: () => void;
    const connected = new Promise<void>((resolve) => {
      disconnect = resolve;
    });
    let release!: () => void;
    const resumed = new Promise<void>((resolve) => {
      release = resolve;
    });
    await startActiveReply(page, () => status);
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${runId}/stream**`,
      async (route) => {
        attempt += 1;
        if (attempt === 1) {
          await connected;
          return route.abort("connectionreset");
        }
        await resumed;
        if (!recovers) return route.abort("connectionreset");
        status = "success";
        return route.fulfill({
          contentType: "text/event-stream",
          body: `event: values\ndata: ${JSON.stringify({ messages: [question, { ...answer, content: "All shelf counts are now verified." }] })}\n\nevent: end\ndata: {}\n\n`,
        });
      },
    );
    await page.goto(chat);
    await expect(page.getByText(answer.content, { exact: true })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toBeVisible();
    disconnect();
    const waiting = page
      .getByRole("status")
      .filter({ hasText: "This reply is not complete yet." });
    await expect(waiting).toBeVisible({ timeout: 10_000 });
    release();
    await expect(waiting).toHaveCount(0);
    if (recovers) {
      await expect(
        page.getByText("All shelf counts are now verified."),
      ).toBeVisible();
    } else {
      const permanent = page
        .getByRole("status")
        .filter({ hasText: "This reply is not complete." });
      await expect(permanent).toContainText("the rest could not be fetched.");
      await expect(
        permanent.getByRole("button", { name: "Ask again" }),
      ).toBeVisible();
    }
  });
}

for (const mode of [
  "all-fail",
  "messages-fail",
  "messages-hang",
  "metadata-hang",
  "history-hang",
] as const) {
  test(`@phone a conversation with ${mode} shows a reload prompt within ten seconds`, async ({
    page,
  }) => {
    seed(page);
    const reads: string[] = [];
    if (mode === "all-fail" || mode === "metadata-hang")
      reads.push(`**/api/langgraph/threads/${MOCK_THREAD_ID}`);
    if (
      mode === "all-fail" ||
      mode === "messages-fail" ||
      mode === "messages-hang"
    )
      reads.push(messagesPath);
    if (mode === "all-fail" || mode === "history-hang")
      reads.push(`**/api/langgraph/threads/${MOCK_THREAD_ID}/history**`);
    const intercept = (route: Route) =>
      mode.endsWith("-hang") ? undefined : route.fulfill({ status: 500 });
    for (const pattern of reads) await page.route(pattern, intercept);
    const started = Date.now();
    await page.goto(chat);
    await expect(
      page
        .getByRole("alert")
        .filter({ hasText: "This conversation could not be loaded." }),
    ).toBeVisible({ timeout: Math.max(1, 10_000 - (Date.now() - started)) });
    await expect(
      page.getByRole("textbox", { name: "Message", exact: true }),
    ).toHaveCount(0);
    for (const pattern of reads) await page.unroute(pattern, intercept);
    await page.getByRole("button", { name: "Reload conversation" }).click();
    await expect(page.getByText(answer.content)).toBeVisible();
  });
}

test("@phone one lost read of the messages is made again without a notice", async ({
  page,
}) => {
  seed(page);
  let reads = 0;
  await page.route(messagesPath, (route) =>
    ++reads === 1 ? route.abort("connectionfailed") : route.fallback(),
  );
  await page.goto(chat);
  // The saved state may show the answer before the second read is made.
  await expect.poll(() => reads).toBeGreaterThan(1);
  await expect(page.getByText(answer.content)).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Reload conversation" }),
  ).toHaveCount(0);
});

test("@phone an absent or private conversation stays on the unknown-address page", async ({
  page,
}) => {
  seed(page);
  for (const status of [404, 403]) {
    const metadata = `**/api/langgraph/threads/${MOCK_THREAD_ID}`;
    await page.route(metadata, (route) => route.fulfill({ status }));
    await page.route(messagesPath, (route) => route.fulfill({ status }));
    const historyPath = `**/api/langgraph/threads/${MOCK_THREAD_ID}/history**`;
    await page.route(historyPath, (route) => route.fulfill({ status }));
    await page.goto(chat);
    await expect(
      page.getByRole("heading", { name: "This address does not open a page." }),
    ).toBeVisible();
    await expect(page).toHaveURL(chat);
    await expect(
      page.getByRole("textbox", { name: "Message", exact: true }),
    ).toHaveCount(0);
    await page.unroute(metadata);
    await page.unroute(messagesPath);
    await page.unroute(historyPath);
  }
});

test("@phone an undelivered-file warning leaves space above the file card", async ({
  page,
}) => {
  seed(page, [question, { ...answer, run_id: runId }]);
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/runs`, (route) =>
    route.fulfill({
      json: [
        {
          ...currentRun("success"),
          stop_reason: "artifact_delivery_incomplete",
        },
      ],
    }),
  );
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/runs/${runId}/delivery`,
    (route) =>
      route.fulfill({
        json: {
          available: true,
          run_id: runId,
          message: "The run did not present its output.",
          undelivered_paths: [files[0]],
          undelivered_count: 1,
        },
      }),
  );
  await page.goto(chat);
  const notice = page.getByTestId("undelivered-files-notice");
  const header = notice.getByText(/wasn't attached to the reply above/);
  const opener = notice.getByRole("button", {
    name: "Open stock.xlsx, Excel spreadsheet",
  });
  await expect(header).toBeVisible();
  await expect(opener).toBeVisible();
  const gap = await notice.evaluate(
    (element) =>
      element.children[1]!.getBoundingClientRect().top -
      element.children[0]!.getBoundingClientRect().bottom,
  );
  expect(gap).toBeGreaterThanOrEqual(8);
});
