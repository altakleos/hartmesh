import { expect, test, type Page } from "@playwright/test";

import { model, serve, usual } from "./utils/chat-options";
import { MOCK_THREAD_ID } from "./utils/mock-api";

const careful = model("careful", "Careful model");
const TEXT = "Count the boxes on the shelf.";
const LOADED = { timeout: 15_000 };
const AGENT = "/workspace/agents/letters/chats";

/** An answer of the server that comes when it is told to. */
function held() {
  let release: () => void = () => undefined;
  const asked = { times: 0 };
  const answer = new Promise<void>((resolve) => (release = resolve));
  return { answer, asked, release: () => release() };
}

const answers = {
  features: "**/api/features",
  models: "**/api/models",
  handover: "**/api/model-choices/from-browser",
  setting: "**/api/model-choices/new-chats",
  chat: "**/api/threads/*/model-choice",
  agent: "**/api/agents/letters",
};
type Answer = keyof typeof answers;

/** A server that keeps "Careful model" for new chats and for the chat, and is slow with *late*. */
async function open(page: Page, address: string, ...late: Answer[]) {
  const kept = { model_name: "careful", mode: null };
  const server = await serve(page, {
    models: [usual, careful],
    chat: kept,
    answered: [{ type: "ai", id: "counted", content: "There are twelve." }],
  });
  server.newChats = kept;
  await page.route(answers.agent, (route) =>
    route.fulfill({ json: { name: "letters", model: null } }),
  );
  await page.route("**/api/threads/*/uploads", (route) =>
    route.fulfill({
      json: {
        success: true,
        message: "Uploaded",
        files: [
          {
            filename: "list.txt",
            size: 5,
            path: "list.txt",
            virtual_path: "/mnt/user-data/uploads/list.txt",
            artifact_url: "/api/threads/test/uploads/list.txt",
          },
        ],
      },
    }),
  );
  const waits = Object.fromEntries(late.map((one) => [one, held()])) as Record<
    Answer,
    ReturnType<typeof held>
  >;
  for (const one of late)
    await page.route(answers[one], async (route) => {
      waits[one].asked.times += 1;
      await waits[one].answer;
      await route.fallback();
    });
  const runs: { input: { messages: Record<string, unknown>[] } }[] = [];
  const addresses: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith("/runs/stream")
    ) {
      addresses.push(request.url());
      runs.push(request.postDataJSON() as (typeof runs)[number]);
    }
  });
  await page.goto(address);
  return { server, waits, runs, addresses };
}

const box = (page: Page) => page.getByRole("textbox", { name: "Message" });
const send = (page: Page) =>
  page.getByRole("button", { name: "Send", exact: true });

const PRESSES = {
  Enter: (page: Page) => box(page).press("Enter"),
  "a click": (page: Page) => send(page).click({ timeout: 3_000 }),
  "a touch": (page: Page) => send(page).tap({ timeout: 3_000 }),
};

async function write(page: Page, file: boolean) {
  await expect(box(page)).toBeEnabled(LOADED);
  if (file)
    await page
      .getByLabel("Upload files")
      .first()
      .setInputFiles({
        name: "list.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("boxes"),
      });
  await box(page).fill(TEXT);
}

/** One message, with all of it, by the model that is kept. */
async function went(
  page: Page,
  { runs, server }: Awaited<ReturnType<typeof open>>,
  file = false,
) {
  await expect.poll(() => runs.length).toBe(1);
  // In a new chat the stand-in answers with a conversation of its own.
  await expect(page.getByTestId("main-message-list")).toContainText(
    /Count the boxes on the shelf\.|Hello from DeerFlow!/,
  );
  // A second one would have come by now.
  await page.waitForTimeout(500);
  expect(runs).toHaveLength(1);
  const message = JSON.stringify(runs[0]!.input.messages.at(-1));
  expect(message).toContain(TEXT);
  if (file) expect(message).toContain("list.txt");
  expect(server.sent[0]).toMatchObject({ model_name: "careful" });
  await expect(box(page)).toHaveValue("");
  await expect(page.getByLabel("Remove list.txt")).toHaveCount(0);
}

test.use({ hasTouch: true });

for (const [how, press] of Object.entries(PRESSES))
  for (const file of [false, true])
    for (const [slow, address] of [
      ["setting", "/workspace/chats/new"],
      ["handover", "/workspace/chats/new"],
      ["chat", `/workspace/chats/${MOCK_THREAD_ID}`],
      ["setting", `${AGENT}/new`],
      ["chat", `${AGENT}/${MOCK_THREAD_ID}`],
    ] as const) {
      const where = address.replace(MOCK_THREAD_ID, "one");
      test(`${how} is kept${file ? " with its file" : ""} while the ${slow} is read at ${where}`, async ({
        page,
      }) => {
        // An agent's page has its box only once the features are known.
        const early = !address.startsWith(AGENT);
        const opened = await open(
          page,
          address,
          slow,
          ...(early ? (["features"] as const) : []),
        );
        if (slow === "handover") {
          // Nothing is kept yet: what new chats start with comes with the hand-over.
          let handed = false;
          await page.route(answers.handover, async (route) => {
            await opened.waits.handover.answer;
            handed = true;
            await route.fulfill({ status: 204 });
          });
          await page.route(answers.setting, (route) =>
            route.fulfill({
              json: handed
                ? { model_name: "careful", mode: null, kept: true }
                : { model_name: null, mode: null, kept: false },
            }),
          );
        }
        await write(page, file);
        await expect(send(page)).toBeEnabled();
        // Now the server says that it keeps choices, and which one isn't known yet.
        if (early) opened.waits.features.release();
        await expect(page.getByTestId("model-availability")).toBeVisible();
        await press(page);
        expect(opened.runs).toHaveLength(0);
        await expect(box(page)).toHaveValue(TEXT);
        opened.waits[slow].release();
        await went(page, opened, file);
      });
    }

test("Send is offered once the AI models are there, and sends then", async ({
  page,
}) => {
  const opened = await open(page, "/workspace/chats/new", "models", "setting");
  await write(page, true);
  await expect(send(page)).toBeDisabled();
  await box(page).press("Enter");
  await expect(box(page)).toHaveValue(TEXT);
  opened.waits.models.release();
  await expect(send(page)).toBeEnabled();
  await box(page).press("Enter");
  expect(opened.runs).toHaveLength(0);
  opened.waits.setting.release();
  await went(page, opened, true);
});

test("a second press while the first one waits sends nothing twice", async ({
  page,
}) => {
  const opened = await open(page, "/workspace/chats/new", "setting");
  await write(page, false);
  await expect(send(page)).toBeEnabled();
  await box(page).press("Enter");
  await box(page).press("Enter");
  await send(page).click();
  opened.waits.setting.release();
  await went(page, opened);
});

test("what is written on while a press waits stays in the box", async ({
  page,
}) => {
  const opened = await open(page, "/workspace/chats/new", "setting");
  await write(page, false);
  await expect(send(page)).toBeEnabled();
  await box(page).press("Enter");
  await box(page).press("End");
  await box(page).pressSequentially(" And the lids.");
  opened.waits.setting.release();
  await expect.poll(() => opened.runs.length).toBe(1);
  const message = JSON.stringify(opened.runs[0]!.input.messages.at(-1));
  expect(message).toContain(TEXT);
  expect(message).not.toContain("lids");
  await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
  await expect(box(page)).toHaveValue(/And the lids\./);
});

test("a press goes on without the choice when that takes too long", async ({
  page,
}) => {
  const opened = await open(page, "/workspace/chats/new", "setting");
  await write(page, false);
  await expect(send(page)).toBeEnabled();
  await box(page).press("Enter");
  await expect.poll(() => opened.runs.length, { timeout: 10_000 }).toBe(1);
  // The server has it, so none is named here.
  expect(opened.server.sent[0]!.model_name).toBeUndefined();
});

test("a press that waits doesn't follow into another chat", async ({
  page,
}) => {
  const opened = await open(page, "/workspace/chats/new", "setting");
  await write(page, false);
  await expect(send(page)).toBeEnabled();
  await box(page).press("Enter");
  await page.getByRole("link", { name: "Shelves" }).first().click();
  await expect(page).toHaveURL(new RegExp(`${MOCK_THREAD_ID}$`));
  opened.waits.setting.release();
  await page.waitForTimeout(1_000);
  expect(opened.runs).toHaveLength(0);
  await page.getByRole("link", { name: "New chat", exact: true }).click();
  await expect(box(page)).toHaveValue(TEXT);
});

for (const found of [false, true])
  test(`Enter in the side chat waits for the chat's choice, too${found ? ", also when its thread is found meanwhile" : ""}`, async ({
    page,
  }) => {
    const search = held();
    const aside = "00000000-0000-0000-0000-0000000005de";
    const opened = await open(
      page,
      `/workspace/chats/${MOCK_THREAD_ID}`,
      "features",
      "chat",
    );
    await page.route("**/threads/search", async (route) => {
      if (!route.request().postData()?.includes("deerflow_sidecar"))
        return route.fallback();
      await search.answer;
      await route.fulfill({
        json: found
          ? [
              {
                thread_id: aside,
                status: "idle",
                values: { title: "Aside" },
                metadata: {
                  deerflow_sidecar: true,
                  parent_thread_id: MOCK_THREAD_ID,
                },
              },
            ]
          : [],
      });
    });
    await expect(box(page)).toBeEnabled(LOADED);
    await page
      .getByTestId("main-message-list")
      .getByText("There are twelve.")
      .evaluate((answer) => {
        window.getSelection()!.selectAllChildren(answer);
        answer.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      });
    await page.getByRole("button", { name: /ask in side chat/i }).click();
    const side = page.getByPlaceholder(/deeper follow-up/i);
    await side.fill(TEXT);
    const button = side
      .locator("xpath=ancestor::form")
      .locator('button[type="submit"]');
    await expect(button).toBeEnabled();
    opened.waits.features.release();
    await expect(
      page.getByRole("status").filter({ hasText: "Loading models" }).first(),
    ).toBeVisible();
    await side.press("Enter");
    await expect(side).toHaveValue(TEXT);
    const answered = page.waitForResponse(
      (one) =>
        one.url().endsWith("/threads/search") &&
        !!one.request().postData()?.includes("deerflow_sidecar"),
    );
    search.release();
    await answered;
    await page.waitForTimeout(300);
    expect(opened.runs).toHaveLength(0);
    opened.waits.chat.release();
    await expect.poll(() => opened.runs.length).toBe(1);
    await page.waitForTimeout(500);
    expect(opened.runs).toHaveLength(1);
    expect(JSON.stringify(opened.runs[0])).toContain(TEXT);
    if (found) expect(opened.addresses[0]).toContain(aside);
    await expect(side).toHaveValue("");
  });

for (const width of [390, 1280]) {
  test(`a file removed while a press waits does not go, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    const opened = await open(page, "/workspace/chats/new", "setting");
    let uploads = 0;
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        new URL(request.url()).pathname.endsWith("/uploads")
      )
        uploads += 1;
    });
    await write(page, true);
    await expect(send(page)).toBeEnabled();
    await box(page).press("Enter");
    await page.getByLabel("Remove list.txt").click();
    opened.waits.setting.release();
    await expect.poll(() => opened.runs.length).toBe(1);
    const message = JSON.stringify(opened.runs[0]!.input.messages.at(-1));
    expect(message).toContain(TEXT);
    expect(message).not.toContain("list.txt");
    expect(uploads).toBe(0);
    await expect(box(page)).toHaveValue("");
  });

  test(`what is removed from the side chat while a press waits does not go, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    const aside = "00000000-0000-0000-0000-0000000005de";
    const opened = await open(
      page,
      `/workspace/chats/${MOCK_THREAD_ID}`,
      "features",
      "chat",
    );
    await page.route("**/threads/search", async (route) => {
      if (!route.request().postData()?.includes("deerflow_sidecar"))
        return route.fallback();
      await route.fulfill({
        json: [
          {
            thread_id: aside,
            status: "idle",
            values: { title: "Aside" },
            metadata: {
              deerflow_sidecar: true,
              parent_thread_id: MOCK_THREAD_ID,
            },
          },
        ],
      });
    });
    let uploads = 0;
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        new URL(request.url()).pathname.endsWith("/uploads")
      )
        uploads += 1;
    });
    await expect(box(page)).toBeEnabled(LOADED);
    await page
      .getByTestId("main-message-list")
      .getByText("There are twelve.")
      .evaluate((answer) => {
        window.getSelection()!.selectAllChildren(answer);
        answer.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      });
    await page.getByRole("button", { name: /ask in side chat/i }).click();
    const side = page.getByPlaceholder(/deeper follow-up/i);
    await side
      .locator("xpath=ancestor::form/preceding-sibling::input[@type='file']")
      .setInputFiles({
        name: "list.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("lids"),
      });
    await side.fill(TEXT);
    opened.waits.features.release();
    await expect(
      page.getByRole("status").filter({ hasText: "Loading models" }).first(),
    ).toBeVisible();
    await expect(
      side.locator("xpath=ancestor::form").locator('button[type="submit"]'),
    ).toBeEnabled();
    await side.press("Enter");
    await side
      .locator("xpath=ancestor::form")
      .getByRole("button", { name: "Remove attachment" })
      .click();
    const reference = page.getByTestId("sidecar-reference-attachment");
    await reference.getByRole("button").last().click();
    await expect(reference).toHaveCount(0);
    opened.waits.chat.release();
    await expect.poll(() => opened.runs.length).toBe(1);
    const sent = JSON.stringify(opened.runs[0]!.input.messages);
    expect(sent).toContain(TEXT);
    // The stand-in server calls every upload "list.txt".
    expect.soft(uploads).toBe(0);
    expect.soft(sent).not.toContain("list.txt");
    // The removed passage is not quoted with the question.
    expect
      .soft(opened.runs[0]!.input.messages.at(-1)!.additional_kwargs)
      .toEqual({
        sidecar_visible_message: true,
      });
  });
}
