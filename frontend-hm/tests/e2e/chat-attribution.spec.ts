import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test } from "@playwright/test";

import {
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const attribution = { kind: "other_model", asked: "Amber", answered: "Blue" };
const human = { type: "human", id: "first", content: "What is a good time?" };
const answer = { type: "ai", id: "done", content: "At nine in the morning." };
const partial = "Let's try midnight";

for (const [kind, en, zh] of [
  [
    "other_model",
    "Amber could not answer, so Blue did.",
    "Amber 未能回答，因此由 Blue 回答。",
  ],
  [
    "other_model_without_pictures",
    "Amber could not answer, so Blue did, without the pictures.",
    "Amber 未能回答，因此由 Blue 回答，但它看不到图片。",
  ],
  [
    "no_longer_offered",
    "Amber is no longer offered here, so Blue answered.",
    "这里不再提供 Amber，因此由 Blue 回答。",
  ],
] as const) {
  test(
    "saved response in two locales: " + kind + " @phone",
    async ({ page, context, baseURL }) => {
      const messages = [
        human,
        {
          ...answer,
          additional_kwargs: { model_line: { ...attribution, kind } },
        },
        { ...human, id: "later", content: "Anything else?" },
        { ...answer, id: "later-two", content: "Have a good day." },
      ];
      mockLangGraphAPI(page, {
        threads: [
          { thread_id: MOCK_THREAD_ID, title: "Morning plans", messages },
        ],
      });
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await expect(page.getByText(en)).toHaveCount(1);
      const first = page.getByText(answer.content);
      await expect(first).toBeVisible();
      const order = await page.getByText(en).evaluate((node, text) => {
        const next = document.createTreeWalker(
          document.body,
          NodeFilter.SHOW_TEXT,
        );
        next.currentNode = node;
        while (next.nextNode())
          if (next.currentNode.nodeValue === text) return true;
        return false;
      }, answer.content);
      expect(order).toBe(true);
      await context.addCookies([
        { name: "locale", value: "zh-CN", url: baseURL! },
      ]);
      await page.reload();
      await expect(page.getByText(zh)).toHaveCount(1);
    },
  );
}
test("a copied document reply retains its label without tool data @phone @file-dock", async ({
  page,
}) => {
  const copied = {
    type: "ai",
    content: "",
    id: "copied",
    additional_kwargs: { model_line: attribution },
  };
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Morning plans",
        messages: [human, copied],
      },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText(human.content)).toBeVisible();
  await expect(
    page.getByText("Amber could not answer, so Blue did."),
  ).toBeVisible();
});

for (const withText of [false, true]) {
  test(`label before a returned document${withText ? " moved below text" : ""} @phone @file-dock`, async ({
    page,
  }) => {
    const artifacts = ["/mnt/user-data/outputs/agenda.md"];
    const presentation = {
      type: "ai",
      id: "present",
      content: "",
      tool_calls: [
        { name: "present_files", id: "files", args: { filepaths: artifacts } },
      ],
      additional_kwargs: { model_line: attribution },
    };
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Morning plans",
          messages: [human, presentation, ...(withText ? [answer] : [])],
          artifacts,
        },
      ],
    });
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const file = page.getByRole("button", { name: /^Open agenda.md/ });
    await expect(file).toBeVisible();
    const notice = page.getByText("Amber could not answer, so Blue did.");
    await expect(notice).toBeVisible();
    const first = withText ? page.getByText(answer.content) : file;
    await expect(first).toBeVisible();
    expect((await notice.boundingBox())!.y).toBeLessThan(
      (await first.boundingBox())!.y,
    );
  });
}

const frame = (event: string, data: unknown) =>
  `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
function piece(id: string, content: string) {
  return frame("messages", [
    {
      type: "AIMessageChunk",
      content,
      id,
      additional_kwargs: {},
      response_metadata: {},
      tool_calls: [],
      tool_call_chunks: [],
      invalid_tool_calls: [],
    },
    {},
  ]);
}
test("a replacement removes interrupted text while streaming @phone", async ({
  page,
}) => {
  let stream!: ServerResponse;
  const followUp = { ...human, id: "follow-up", content: "Help choose" };
  const messages: unknown[] = [human];
  const server = createServer((req, res) => {
    if (!acceptStreamRequest(req, res)) return;
    stream = res;
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
    });
    res.write(
      frame("metadata", { thread_id: MOCK_THREAD_ID, run_id: MOCK_RUN_ID }) +
        frame("values", { messages: [human, followUp] }) +
        piece("unfinished", partial),
    );
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  mockLangGraphAPI(page, {
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Morning plans", messages }],
  });
  await connectRunStream(page, `http://127.0.0.1:${port}`);
  try {
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const field = page.getByPlaceholder("Type your message");
    await field.fill(followUp.content);
    await field.press("Enter");
    await expect(page.getByText(partial)).toBeVisible();
    stream.write(
      frame("custom", { type: "llm.withdrawn", withdrawn: ["unfinished"] }) +
        frame("custom", {
          type: "llm.stand_in",
          message_id: answer.id,
          line: attribution,
        }) +
        piece(answer.id, answer.content),
    );
    await expect(page.getByText(answer.content)).toBeVisible();
    await expect(page.getByText(partial)).toHaveCount(0);
    await expect(
      page.getByText("Amber could not answer, so Blue did."),
    ).toHaveCount(1);
    const additional_kwargs = { model_line: attribution };
    messages.push(followUp, { ...answer, additional_kwargs });
    stream.end(
      frame("values", { messages: [human, followUp, answer] }) +
        frame("end", {}),
    );
    await expect(
      page.getByRole("button", { name: "Stop current work", exact: true }),
    ).toHaveCount(0);
    await expect(page.getByText(answer.content)).toBeVisible();
    await expect(page.getByText(partial)).toHaveCount(0);
    await expect(
      page.getByText("Amber could not answer, so Blue did."),
    ).toHaveCount(1);
  } finally {
    server.closeAllConnections();
    server.close();
  }
});
