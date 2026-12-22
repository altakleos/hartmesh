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

const savedNotice =
  "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.";
const marker = {
  model_length_termination: { detector: "stream_truncated_tool_call" },
};

for (const [language, code] of [
  ["json", '{ "count": 1'],
  ["xml", "<row>Receipt B verified</row>"],
  ["mermaid", "flowchart TD\nA --> B"],
] as const) {
  const example = language === "xml" ? "finished" : "unfinished";
  test(`${example} ${language} keeps recovery outside the answer in a live turn and history @phone`, async ({
    page,
    context,
    baseURL,
  }) => {
    const history: unknown[] = [];
    const request = { type: "human", id: "asked", content: "Show the figures" };
    const block = `\`\`\`${language}\n${code}`;
    const partial =
      language === "xml" ? block + "\n```\n\nThe records agree." : block;
    const reply = {
      type: "ai",
      id: "partial",
      content: partial + "\n\n" + savedNotice,
      additional_kwargs: marker,
    };
    let stream: ServerResponse | undefined;
    const server = createServer((req, res) => {
      if (!acceptStreamRequest(req, res)) return;
      stream = res;
      res.writeHead(200, {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
      });
      res.write(
        "event: metadata\ndata: " +
          JSON.stringify({ thread_id: MOCK_THREAD_ID, run_id: MOCK_RUN_ID }) +
          "\n\n",
      );
      res.write(
        "event: values\ndata: " +
          JSON.stringify({ messages: [request, reply] }) +
          "\n\n",
      );
    });
    await new Promise<void>((resolve) =>
      server.listen(0, "127.0.0.1", resolve),
    );
    try {
      mockLangGraphAPI(page, {
        threads: [
          { thread_id: MOCK_THREAD_ID, title: "Figures", messages: history },
        ],
      });
      await connectRunStream(
        page,
        `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
      );
      await page.addInitScript(() =>
        Object.defineProperty(navigator, "clipboard", {
          configurable: true,
          value: {
            writeText: async (text: string) => {
              (window as Window & { copiedCode?: string }).copiedCode = text;
            },
          },
        }),
      );
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      const field = page.getByPlaceholder("Type your message");
      await field.fill(request.content);
      await field.press("Enter");
      const warning = page.getByRole("status").filter({
        hasText:
          "The reply was interrupted. The actions in that reply did not run.",
      });
      await expect(warning).toHaveCount(1);
      await expect(warning).toBeVisible();
      await expect(warning).toContainText(
        "Check the earlier results in the conversation before continuing.",
      );
      await expect(page.getByText(savedNotice, { exact: true })).toHaveCount(0);

      if (language === "xml") {
        await expect(page.getByText("The records agree.")).toBeVisible();
      }
      history.push(request, {
        ...reply,
        content: [
          { type: "text", text: partial },
          { type: "text", text: "\n\n" + savedNotice },
        ],
      });
      stream!.end("event: end\ndata: {}\n\n");
      await context.addCookies([
        { name: "locale", value: "zh-CN", url: baseURL! },
      ]);
      await page.reload();
      const localized = page
        .getByRole("status")
        .filter({ hasText: "回复已中断，这条回复中计划的操作没有执行。" });
      await expect(localized).toHaveCount(1);
      await expect(localized).toBeVisible();
      await expect(localized).toContainText(
        "请先查看对话中此前的结果，再决定下一步。",
      );
      await expect(page.getByText(savedNotice, { exact: true })).toHaveCount(0);
      const expectedCopy = [
        "回复已中断，这条回复中计划的操作没有执行。",
        "请先查看对话中此前的结果，再决定下一步。",
        "",
        partial,
      ].join("\n");
      const readClipboard = () =>
        page.evaluate(
          () => (window as Window & { copiedCode?: string }).copiedCode,
        );
      const latestCopy = page
        .getByTestId("latest-reply-actions")
        .getByRole("button", { name: "复制", exact: true });
      await latestCopy.click();
      expect(await readClipboard()).toBe(expectedCopy);
      if (language !== "mermaid") {
        await page
          .locator('[data-streamdown="code-block-copy-button"]')
          .click();
        const copied = await page.evaluate(
          () => (window as Window & { copiedCode?: string }).copiedCode,
        );
        expect(copied?.trimEnd()).toBe(code);
      } else {
        await expect(page.getByLabel("Mermaid chart")).toBeVisible();
      }
      if (await page.evaluate(() => matchMedia("(hover: hover)").matches)) {
        history.push(
          { type: "human", id: "next-question", content: "What came next?" },
          { type: "ai", id: "next-answer", content: "A new reply." },
        );
        await page.reload();
        const earlier = page
          .locator("[data-assistant-turn]")
          .filter({ has: localized });
        await earlier.hover();
        await earlier
          .getByRole("button", { name: "复制", exact: true })
          .click();
        expect(await readClipboard()).toBe(expectedCopy);
      }
    } finally {
      server.closeAllConnections();
      server.close();
    }
  });
}
