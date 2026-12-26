import { once } from "node:events";
import {
  createServer,
  type IncomingMessage,
  type ServerResponse,
} from "node:http";

import { expect, test, type Route } from "@playwright/test";

import { synthDetail, SYNTH_ID } from "../fixtures/synth";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const RUN_A = "00000000-0000-0000-0000-000000000091";
const RUN_B = "00000000-0000-0000-0000-000000000092";
const INPUT_TEXT = "Check the updated requirement";

type SubmittedInput = {
  request_id: string;
  text: string;
  mode: "queue" | "steer";
};

/**
 * A run that accepts Queue/Steer inputs is followed by the open chat even when
 * this page did not start it. A rejected input keeps the draft; the next send
 * targets the run then active, under a new request ID.
 */
for (const mode of ["queue", "steer"] as const) {
  test(`@phone ${mode} keeps a rejected draft and sends it to the next active run`, async ({
    page,
  }) => {
    let activeRunId = RUN_A;
    let acceptedInput: Record<string, unknown> | undefined;
    const submissions: Array<SubmittedInput & { runId: string }> = [];
    const streams = new Map<string, Route>();
    const run = (runId: string) => ({
      run_id: runId,
      thread_id: MOCK_THREAD_ID,
      assistant_id: "lead_agent",
      status: runId === activeRunId ? "running" : "success",
      metadata: {},
      kwargs: {},
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });
    mockLangGraphAPI(page, {
      features: { runInputs: true },
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Queue and Steer",
          messages: [
            { type: "human", id: "human-original", content: "Start working" },
          ],
        },
      ],
    });
    await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
      route.fulfill({
        json: {
          items: acceptedInput ? [acceptedInput] : [],
          active_run_id: activeRunId,
        },
      }),
    );
    await page.route(
      new RegExp(
        `/api/langgraph/threads/${MOCK_THREAD_ID}/runs/(${RUN_A}|${RUN_B})(?:\\?|$)`,
      ),
      (route) => {
        const runId = new URL(route.request().url()).pathname
          .split("/")
          .at(-1)!;
        return route.fulfill({ json: run(runId) });
      },
    );
    // Hold each joined stream until the test finishes that run, so receiving
    // B's join request proves the page adopted the new run with its draft.
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/*/stream*`,
      (route) => {
        const runId = new URL(route.request().url()).pathname
          .split("/")
          .at(-2)!;
        streams.set(runId, route);
      },
    );
    await page.route(
      `**/api/threads/${MOCK_THREAD_ID}/runs/*/inputs`,
      (route) => {
        const runId = new URL(route.request().url()).pathname
          .split("/")
          .at(-2)!;
        const body = route.request().postDataJSON() as SubmittedInput;
        submissions.push({ ...body, runId });
        if (runId === RUN_A)
          return route.fulfill({
            status: 409,
            json: { detail: "Run is finishing; this input was not accepted" },
          });
        acceptedInput = {
          id: body.request_id,
          target_run_id: runId,
          message_id: "human-update",
          text: body.text,
          mode: body.mode,
          status: "pending",
          created_at: "2026-01-01T00:00:01Z",
        };
        return route.fulfill({ json: acceptedInput });
      },
    );

    async function finishStream(runId: string) {
      const route = streams.get(runId);
      if (!route) return;
      streams.delete(runId);
      await route.fulfill({
        contentType: "text/event-stream",
        body:
          `event: metadata\ndata: ${JSON.stringify({ run_id: runId, thread_id: MOCK_THREAD_ID })}\n\n` +
          "event: end\ndata: {}\n\n",
      });
    }

    try {
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await expect.poll(() => streams.has(RUN_A)).toBe(true);
      const textarea = page.getByPlaceholder("Type your message");
      const send = page.getByRole("button", { name: "Send", exact: true });
      await expect(
        page.getByRole("button", { name: "Stop current work", exact: true }),
      ).toBeVisible();
      await textarea.fill(INPUT_TEXT);
      if (mode === "steer") {
        await page
          .getByRole("radio", { name: /^Use it in this reply/ })
          .check();
      }
      await send.click();
      await expect(
        page.getByText(
          "The message was not confirmed. Check the status and try again; your draft is kept.",
        ),
      ).toBeVisible();
      await expect(textarea).toHaveValue(INPUT_TEXT);
      expect(submissions).toHaveLength(1);
      expect(submissions[0]).toMatchObject({
        runId: RUN_A,
        text: INPUT_TEXT,
        mode,
      });

      activeRunId = RUN_B;
      await finishStream(RUN_A);
      await expect.poll(() => streams.has(RUN_B)).toBe(true);
      await send.click();
      await expect.poll(() => submissions.length).toBe(2);
      expect(submissions[1]).toMatchObject({
        runId: RUN_B,
        text: INPUT_TEXT,
        mode,
      });
      expect(submissions[1]!.request_id).not.toBe(submissions[0]!.request_id);
      await expect(textarea).toHaveValue("");
      await expect(
        page.getByTestId("run-inputs").getByText(INPUT_TEXT),
      ).toBeVisible();
      const row = page
        .getByTestId("run-input-item")
        .filter({ hasText: INPUT_TEXT });
      await expect(row).toContainText(
        mode === "queue"
          ? "Waiting. It is sent when this reply is finished."
          : "Waiting to be used in this reply.",
      );
      if (mode === "steer" && acceptedInput) {
        acceptedInput = { ...acceptedInput, status: "applied" };
        await expect(row).toContainText("Used in the reply above.", {
          timeout: 7000,
        });
      }
    } finally {
      await Promise.all([...streams.keys()].map(finishStream));
    }
  });
}

for (const kind of ["ordinary", "synth"] as const) {
  test(`@phone ${kind} composer queues two same-named files with their own messages`, async ({
    page,
  }) => {
    const synth = kind === "synth";
    const resident = synthDetail({ owner_id: "default", name: "Analyst" });
    let stream: Route | undefined;
    let ordinaryUploads = 0;
    const receipts = [] as Array<Record<string, unknown>>;
    const submissions = [] as Array<{
      input: SubmittedInput;
      files: { name: string; content: string }[];
    }>;
    mockLangGraphAPI(page, {
      features: { runInputs: true, agentInstancesEnabled: synth },
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Attachment queue",
          agent_instance: synth
            ? {
                id: SYNTH_ID,
                name: resident.name,
                status: "active",
                requester_id: "default",
              }
            : null,
          messages: [
            { type: "human", id: "human-original", content: "Start working" },
          ],
        },
      ],
    });
    if (synth) {
      await page.route(`**/api/agent-instances/${SYNTH_ID}`, (route) =>
        route.fulfill({ json: resident }),
      );
      await page.route(
        `**/api/agent-instances/${SYNTH_ID}/conversations/${MOCK_THREAD_ID}/participants`,
        (route) =>
          route.fulfill({
            json: { kind: "chat", participants: [], requester_id: "default" },
          }),
      );
    }
    await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
      route.fulfill({
        json: {
          items: receipts,
          active_run_id: RUN_A,
          ...(synth ? { active_run_modes: ["queue"] } : {}),
        },
      }),
    );
    await page.route(
      new RegExp(
        `/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${RUN_A}(?:\\?|$)`,
      ),
      (route) =>
        route.fulfill({
          json: {
            run_id: RUN_A,
            thread_id: MOCK_THREAD_ID,
            assistant_id: "lead_agent",
            status: "running",
            metadata: {},
            kwargs: {},
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        }),
    );
    await page.route(
      `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${RUN_A}/stream*`,
      (route) => {
        stream = route;
      },
    );
    // WebKit's request inspector omits multipart file bytes. Receive the
    // browser's real upload on loopback and keep testing both file contents.
    async function handleUpload(
      request: IncomingMessage,
      response: ServerResponse,
    ) {
      response.setHeader("Content-Type", "application/json");
      if (request.headers.origin) {
        response.setHeader(
          "Access-Control-Allow-Origin",
          request.headers.origin,
        );
        response.setHeader("Access-Control-Allow-Credentials", "true");
        response.setHeader("Access-Control-Allow-Methods", "POST, OPTIONS");
        response.setHeader(
          "Access-Control-Allow-Headers",
          "content-type, x-csrf-token",
        );
      }
      if (request.method === "OPTIONS") {
        response.writeHead(204).end();
        return;
      }
      const chunks: Buffer[] = [];
      try {
        for await (const chunk of request) {
          chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
        }
        const form = await new Response(new Uint8Array(Buffer.concat(chunks)), {
          headers: { "Content-Type": request.headers["content-type"]! },
        }).formData();
        const inputPart = form.get("input");
        if (typeof inputPart !== "string")
          throw new Error("Expected the JSON input part");
        const input = JSON.parse(inputPart) as SubmittedInput;
        const parts = form
          .getAll("files")
          .filter((part): part is File => typeof part !== "string");
        const files = await Promise.all(
          parts.map(async (file) => ({
            name: file.name,
            content: await file.text(),
          })),
        );
        submissions.push({ input, files });
        if (submissions.length === 1) {
          response.statusCode = 507;
          response.end(
            JSON.stringify({ detail: { code: "storage-quota-exceeded" } }),
          );
          return;
        }
        const receipt = {
          id: input.request_id,
          target_run_id: RUN_A,
          message_id: input.request_id,
          mode: input.mode,
          text: input.text,
          files: parts.map((file) => ({
            filename: file.name,
            size: file.size,
          })),
          status: "pending",
          created_at: "2026-01-01T00:00:00Z",
        };
        receipts.push(receipt);
        response.end(JSON.stringify(receipt));
      } catch (error) {
        response.statusCode = 500;
        response.end(JSON.stringify({ detail: String(error) }));
      }
    }
    const uploads = createServer((request, response) => {
      void handleUpload(request, response);
    });
    const listening = once(uploads, "listening");
    uploads.listen(0, "127.0.0.1");
    await listening;
    const address = uploads.address();
    if (!address || typeof address === "string")
      throw new Error("The upload fixture did not get a loopback port");
    await page.route(
      `**/api/threads/${MOCK_THREAD_ID}/runs/${RUN_A}/inputs`,
      (route) =>
        route.continue({
          url: `http://127.0.0.1:${address.port}/inputs`,
        }),
    );

    // Browser files belong to Queue as soon as they are attached in this mode.
    page.on("request", (request) => {
      if (request.method() !== "POST") return;
      const path = new URL(request.url()).pathname;
      if (
        path.endsWith(`/threads/${MOCK_THREAD_ID}/uploads`) ||
        path.endsWith(`/conversations/${MOCK_THREAD_ID}/files/operations`)
      )
        ordinaryUploads++;
    });
    const name = "revision.csv";
    try {
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await expect.poll(() => stream !== undefined).toBe(true);
      const textarea = page.getByPlaceholder("Type your message");
      const send = page.getByRole("button", { name: "Send", exact: true });
      const mode = page.getByRole("radio", { name: /^Use it in this reply/ });
      const attach = page.getByTestId("add-attachments-button");
      const form = page.locator("form");
      const expectDraftFiles = async (count: 0 | 1) => {
        const chip = form
          .locator("[data-device-attachment]")
          .getByText(name, { exact: true });
        const label = form.getByTitle(name, { exact: true });
        await expect(chip).toHaveCount(count);
        await expect(label).toHaveCount(count);
        if (count) {
          await expect(label).toBeVisible();
          await expect(label).toHaveText(name);
        }
      };
      const pick = async (content: string) => {
        await expect(attach).toBeEnabled();
        const chooser = page.waitForEvent("filechooser");
        await attach.click();
        await page
          .getByRole("button", { name: /^Choose a file or take a photo/ })
          .click();
        await (
          await chooser
        ).setFiles({
          name,
          mimeType: "text/csv",
          buffer: Buffer.from(content),
        });
        await expectDraftFiles(1);
      };

      await textarea.fill("Use the first revision");
      await pick("source,first\n");
      if (synth) {
        await expect(mode).toHaveCount(0);
        await expect(
          page.getByRole("radio", { name: /^Send after this reply/ }),
        ).toBeVisible();
      } else {
        await mode.check();
        await expect(attach).toBeDisabled();
        await expect(send).toBeDisabled();
        await expect(
          page
            .locator("form")
            .getByText("Steer accepts text only. Use Queue to send files."),
        ).toBeVisible();
        await expectDraftFiles(1);
        await page
          .getByRole("radio", { name: /^Send after this reply/ })
          .check();
      }

      await send.click();
      await expect(
        page.getByText(
          "There is not enough space to queue these files. Your draft was kept.",
        ),
      ).toBeVisible();
      await expect(textarea).toHaveValue("Use the first revision");
      await expectDraftFiles(1);
      await send.click();
      await expect(
        page.getByText("Message with attachments queued."),
      ).toBeVisible();
      await expect(textarea).toHaveValue("");
      await expectDraftFiles(0);

      await textarea.fill("Use the second revision");
      await pick("source,other\n");
      await send.click();
      await expect(textarea).toHaveValue("");
      await expectDraftFiles(0);
      const rows = page.getByTestId("run-input-item");
      await expect(rows).toHaveCount(2);
      await expect(
        rows.filter({ hasText: "Use the first revision" }),
      ).toContainText(name);
      await expect(
        rows.filter({ hasText: "Use the second revision" }),
      ).toContainText(name);
      expect(submissions).toHaveLength(3);
      expect(submissions[1]).toEqual(submissions[0]);
      expect(submissions[1]).toMatchObject({
        input: { mode: "queue", text: "Use the first revision" },
        files: [{ name, content: "source,first\n" }],
      });
      expect(submissions[2]).toMatchObject({
        input: { mode: "queue", text: "Use the second revision" },
        files: [{ name, content: "source,other\n" }],
      });
      expect(submissions[2]?.input.request_id).not.toBe(
        submissions[1]?.input.request_id,
      );
      expect(ordinaryUploads).toBe(0);
    } finally {
      uploads.close();
      uploads.closeAllConnections();
      await stream
        ?.fulfill({
          contentType: "text/event-stream",
          body: "event: end\ndata: {}\n\n",
        })
        .catch(() => undefined);
    }
  });
}

test("Stop cancels a run the chat followed", async ({ page }) => {
  let activeRunId: string | null = RUN_A;
  const cancelled: string[] = [];
  const streams = new Map<string, Route>();
  mockLangGraphAPI(page, {
    features: { runInputs: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stop a followed run",
        messages: [{ type: "human", id: "human-1", content: "Start working" }],
      },
    ],
  });
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
    route.fulfill({ json: { items: [], active_run_id: activeRunId } }),
  );
  await page.route(
    new RegExp(
      `/api/langgraph/threads/${MOCK_THREAD_ID}/runs/${RUN_A}(?:\\?|$)`,
    ),
    (route) =>
      route.fulfill({
        json: {
          run_id: RUN_A,
          thread_id: MOCK_THREAD_ID,
          assistant_id: "lead_agent",
          status: activeRunId ? "running" : "interrupted",
          metadata: {},
          kwargs: {},
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      }),
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/*/stream*`,
    (route) => {
      streams.set(
        new URL(route.request().url()).pathname.split("/").at(-2)!,
        route,
      );
    },
  );
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/*/cancel*`,
    (route) => {
      cancelled.push(
        new URL(route.request().url()).pathname.split("/").at(-2)!,
      );
      activeRunId = null;
      return route.fulfill({ json: {} });
    },
  );
  try {
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await expect.poll(() => streams.has(RUN_A)).toBe(true);
    await page
      .getByRole("button", { name: "Stop current work", exact: true })
      .click();
    await expect.poll(() => cancelled).toContain(RUN_A);
  } finally {
    for (const route of streams.values())
      await route
        .fulfill({
          contentType: "text/event-stream",
          body: "event: end\ndata: {}\n\n",
        })
        .catch(() => undefined);
  }
});

test("without run_inputs the composer keeps waiting while a run streams", async ({
  page,
}) => {
  let held: Route | undefined;
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "No Queue and Steer",
        messages: [{ type: "human", id: "human-1", content: "Start working" }],
      },
    ],
    runStreamHandler: async (route) => {
      held = route;
    },
  });
  let inputReads = 0;
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) => {
    inputReads += 1;
    return route.fulfill({ json: { items: [], active_run_id: RUN_A } });
  });
  try {
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const textarea = page.getByPlaceholder("Type your message");
    await textarea.fill("First question");
    await textarea.press("Enter");
    await expect.poll(() => held !== undefined).toBe(true);

    await textarea.fill("A follow-up while it runs");
    await textarea.press("Enter");
    await expect(textarea).toHaveValue("A follow-up while it runs");
    await expect(
      page.getByRole("button", { name: "Send", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("group", { name: "When to send your next message" }),
    ).toHaveCount(0);
    expect(inputReads).toBe(0);
  } finally {
    await held
      ?.fulfill({
        contentType: "text/event-stream",
        body: "event: end\ndata: {}\n\n",
      })
      .catch(() => undefined);
  }
});
