import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test, type Page } from "@playwright/test";

import {
  mockLangGraphAPI,
  MOCK_RUN_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";
import {
  acceptStreamRequest,
  connectRunStream,
} from "./utils/run-stream-fixture";

const PATH = "/mnt/user-data/outputs/report.md";
const URL = `write-file:${PATH}?message_id=reply&tool_call_id=write`;
const REQUEST = { type: "human", id: "asked", content: "Write the report" };
const WORDS = "I will put the figures in a report.";
const CALL = {
  id: "write",
  name: "write_file",
  args: { path: PATH, content: "# Figures\n\nReceipt B is verified." },
};
const CUT =
  "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.";
const CAPPED = "The model reached its output limit. Please continue.";

function guarded(notice: string, detector: string) {
  return {
    type: "ai",
    id: "reply",
    content: `${WORDS}\n\n${notice}`,
    tool_calls: [],
    additional_kwargs: { model_length_termination: { detector } },
  };
}

function chunk(content: string, args?: string, first = false) {
  return {
    type: "AIMessageChunk",
    id: "reply",
    content,
    additional_kwargs: {},
    response_metadata: {},
    tool_calls: [],
    invalid_tool_calls: [],
    tool_call_chunks:
      args === undefined
        ? []
        : [
            {
              type: "tool_call_chunk",
              index: 0,
              id: first ? CALL.id : null,
              name: first ? CALL.name : null,
              args,
            },
          ],
  };
}

/** A conversation whose reply has begun to write a file. */
async function startWriting(
  page: Page,
  run: (reply: {
    send: (event: string, data: unknown) => void;
    end: (messages: unknown[]) => void;
  }) => Promise<void>,
) {
  let stream: ServerResponse | undefined;
  const history: unknown[] = [];
  const send = (event: string, data: unknown) =>
    stream!.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  const server = createServer((req, res) => {
    if (!acceptStreamRequest(req, res)) return;
    stream = res;
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      "Content-Location": `/api/threads/${MOCK_THREAD_ID}/runs/${MOCK_RUN_ID}`,
    });
    send("metadata", { thread_id: MOCK_THREAD_ID, run_id: MOCK_RUN_ID });
    send("values", { messages: [REQUEST] });
    send("messages", [chunk(WORDS), {}]);
    send("messages", [chunk("", `{"path":"${PATH}",`, true), {}]);
    send("messages", [chunk("", '"content":"# Figures\\n\\nReceipt B'), {}]);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    mockLangGraphAPI(page, {
      threads: [
        { thread_id: MOCK_THREAD_ID, title: "Report", messages: history },
      ],
    });
    await connectRunStream(
      page,
      `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    );
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const field = page.getByPlaceholder("Type your message");
    await field.fill(REQUEST.content);
    await field.press("Enter");
    await run({
      send,
      end(messages) {
        history.push(...messages);
        send("values", { messages });
        stream!.end("event: end\ndata: {}\n\n");
      },
    });
  } finally {
    server.closeAllConnections();
    server.close();
  }
}

function preview(page: Page) {
  return page
    .locator('#artifacts[aria-hidden="false"], [role="dialog"]')
    .getByRole("heading", { name: "report.md" });
}

test("a cut-off write closes its preview and shows the interruption @phone", async ({
  page,
}, testInfo) => {
  await startWriting(page, async ({ end }) => {
    await expect(preview(page)).toBeVisible();
    end([REQUEST, guarded(CUT, "stream_truncated_tool_call")]);
    await expect(preview(page)).toHaveCount(0);
    const notice = page
      .getByRole("status")
      .filter({ hasText: "The reply was interrupted." });
    await expect(notice).toHaveCount(1);
    await expect(notice).toBeInViewport();
    // The panel of a phone held focus, and hid the notice as it arrived.
    if (testInfo.project.name.endsWith("phone")) {
      await expect(notice).toBeFocused();
    } else {
      await expect(page.getByPlaceholder("Type your message")).toBeFocused();
    }
  });
});

test("a write stopped by the length limit closes its preview @phone", async ({
  page,
}) => {
  await startWriting(page, async ({ end }) => {
    await expect(preview(page)).toBeVisible();
    end([REQUEST, guarded(CAPPED, "openai_compatible_length")]);
    await expect(preview(page)).toHaveCount(0);
    await expect(page.getByText(CAPPED)).toBeInViewport();
    await expect(page.getByPlaceholder("Type your message")).toBeFocused();
  });
});

test("a finished write keeps its preview @phone", async ({ page }) => {
  await startWriting(page, async ({ end }) => {
    await expect(preview(page)).toBeVisible();
    end([
      REQUEST,
      { type: "ai", id: "reply", content: WORDS, tool_calls: [CALL] },
      {
        type: "tool",
        id: "written",
        name: "write_file",
        tool_call_id: "write",
        content: "OK",
      },
      { type: "ai", id: "answer", content: "The report is ready." },
    ]);
    // Present under the panel, so the turn has settled.
    await expect(page.getByText("The report is ready.")).toBeAttached();
    await expect(page.getByText("Receipt B is verified.")).toBeVisible();
    await expect(preview(page)).toBeVisible();
  });
});

test("a cut-off write that was opened again says it was not written @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Report",
        messages: [REQUEST, guarded(CUT, "stream_truncated_tool_call")],
      },
    ],
  });
  const path = `/workspace/chats/${MOCK_THREAD_ID}`;
  await page.goto(path);
  await expect(page.getByText(WORDS)).toBeVisible();
  // The panel a person had open is restored after a reload.
  const restored = await page.evaluate((selectedArtifact) => {
    const key = Object.keys(sessionStorage).find((name) =>
      name.startsWith("deerflow:artifacts:v2:"),
    );
    if (key)
      window.addEventListener("pagehide", () =>
        sessionStorage.setItem(
          key,
          JSON.stringify({ artifacts: [], selectedArtifact, open: true }),
        ),
      );
    return key;
  }, URL);
  expect(restored).toBeTruthy();
  await page.reload();
  await expect(preview(page)).toBeVisible();
  await expect(
    page.getByRole("status").filter({ hasText: "This file was not written." }),
  ).toBeVisible();
});
