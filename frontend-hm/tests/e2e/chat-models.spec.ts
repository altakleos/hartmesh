import { expect, test, type Page } from "@playwright/test";

import { chooseConversationAction } from "./utils/conversation-menu";
import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_SIDECAR_THREAD_ID,
  MOCK_THREAD_ID,
} from "./utils/mock-api";

const LONG_NAME = "Example Reasoning Model With A Long Name"; // 40 characters
const usual = {
  id: "usual",
  name: "usual",
  model: "vendor/usual-identifier",
  display_name: "Usual model",
  supports_thinking: true,
  default: true,
  answering: true,
};
const long = {
  id: "long",
  name: "long",
  model: "vendor/long-identifier",
  display_name: LONG_NAME,
  supports_thinking: true,
  default: false,
  answering: true,
};

function serveModels(page: Page, models: () => unknown[]) {
  return page.route("**/api/models", (route) =>
    route.fulfill({
      json: { models: models(), token_usage: { enabled: false } },
    }),
  );
}

async function openOptions(page: Page) {
  await page.getByTestId("composer-options").click();
  return page.getByRole("dialog", { name: "Options for this message" });
}

async function fillMessage(page: Page, text: string) {
  const input = page.getByPlaceholder("Type your message");
  await input.fill(text);
  // New chat accepts a draft before the model list is ready. Enter only
  // submits once the same button a pointer user would press is enabled.
  const send = page.getByRole("button", { name: "Send", exact: true });
  await expect(send).toBeVisible();
  await expect(send).toBeEnabled();
  return input;
}

test("the model field marks the default and keeps a long name whole @phone", async ({
  page,
}) => {
  expect(LONG_NAME).toHaveLength(40);
  mockLangGraphAPI(page);
  await serveModels(page, () => [usual, { ...long, answering: false }]);
  await page.goto("/workspace/chats/new");
  const dialog = await openOptions(page);
  const field = dialog.getByRole("combobox", { name: "Model" });
  await expect(field.locator("option")).toHaveText([
    "Usual model · Default",
    `${LONG_NAME} · Not answering now`,
  ]);
  await expect(dialog.getByText("vendor/")).toHaveCount(0);
  const box = await field.boundingBox();
  const frame = await dialog.boundingBox();
  expect(box && frame).toBeTruthy();
  expect(box!.x).toBeGreaterThanOrEqual(frame!.x);
  expect(box!.x + box!.width).toBeLessThanOrEqual(frame!.x + frame!.width);
});

test("a pick that stops answering is still sent, and the line says so @phone", async ({
  page,
}) => {
  let answering = true;
  let sent: Record<string, unknown> | undefined;
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      sent = (
        route.request().postDataJSON() as { context: Record<string, unknown> }
      ).context;
      return handleRunStream(route);
    },
  });
  await serveModels(page, () => [usual, { ...long, answering }]);
  await page.goto("/workspace/chats/new");
  let dialog = await openOptions(page);
  await dialog
    .getByRole("combobox", { name: "Model" })
    .selectOption({ value: "long" });
  await page.keyboard.press("Escape");
  answering = false;
  dialog = await openOptions(page);
  await expect(
    dialog.getByText(
      `${LONG_NAME} is not answering now. Another model answers.`,
    ),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  const input = await fillMessage(page, "Send it anyway");
  await input.press("Enter");
  await expect.poll(() => sent?.model_name).toBe("long");
});

test("a message still goes out while no listed model answers @phone", async ({
  page,
}) => {
  let posted = false;
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      posted = true;
      return handleRunStream(route);
    },
  });
  await serveModels(page, () => [
    { ...usual, answering: false },
    { ...long, answering: false },
  ]);
  await page.goto("/workspace/chats/new");
  const dialog = await openOptions(page);
  await expect(dialog.getByText("is not answering now.")).toHaveCount(0);
  await page.keyboard.press("Escape");
  const input = await fillMessage(page, "Is anyone there");
  await input.press("Enter");
  await expect.poll(() => posted).toBe(true);
  await expect(page.getByTestId("model-availability")).toHaveCount(0);
});

test("an agent's side panel names the agent's model until someone picks", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    agents: [{ name: "catalog-agent", model: "long" }],
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Agent conversation",
        messages: [{ type: "ai", id: "parent-ai", content: "Hello there." }],
      },
      {
        thread_id: MOCK_SIDECAR_THREAD_ID,
        title: "Side conversation",
        metadata: { deerflow_sidecar: true, parent_thread_id: MOCK_THREAD_ID },
        messages: [{ type: "ai", id: "side-ai", content: "A side answer." }],
      },
    ],
  });
  await page.route("**/api/agents/catalog-agent", (route) =>
    route.fulfill({ json: { name: "catalog-agent", model: "long" } }),
  );
  await serveModels(page, () => [usual, long]);
  await page.goto(`/workspace/agents/catalog-agent/chats/${MOCK_THREAD_ID}`);
  await chooseConversationAction(page, "sidecar-header-trigger");
  const panel = page.getByTestId("sidecar-panel");
  await expect(panel.getByRole("button", { name: LONG_NAME })).toBeVisible();
  await expect(panel.getByRole("button", { name: "Usual model" })).toHaveCount(
    0,
  );
});

test("with an agent, a pick of the flagged row holds and is sent", async ({
  page,
}) => {
  let sent: Record<string, unknown> | undefined;
  mockLangGraphAPI(page, {
    agents: [{ name: "catalog-agent", model: "long" }],
    runStreamHandler: async (route) => {
      sent = (
        route.request().postDataJSON() as { context: Record<string, unknown> }
      ).context;
      return handleRunStream(route);
    },
  });
  await page.route("**/api/agents/catalog-agent", (route) =>
    route.fulfill({ json: { name: "catalog-agent", model: "long" } }),
  );
  await serveModels(page, () => [usual, long]);
  await page.goto("/workspace/agents/catalog-agent/chats/new");
  const dialog = await openOptions(page);
  const field = dialog.getByRole("combobox", { name: "Model" });
  await expect(field).toHaveValue("long");
  await field.selectOption({ value: "usual" });
  await expect(field).toHaveValue("usual");
  await page.keyboard.press("Escape");
  const input = await fillMessage(page, "Use the default");
  await input.press("Enter");
  await expect.poll(() => sent?.model_name).toBe("usual");
});

test("someone who never picked sends no model name and stores none", async ({
  page,
}) => {
  let sent: Record<string, unknown> | undefined;
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      sent = (
        route.request().postDataJSON() as { context: Record<string, unknown> }
      ).context;
      return handleRunStream(route);
    },
  });
  await serveModels(page, () => [usual, long]);
  await page.goto("/workspace/chats/new");
  const input = await fillMessage(page, "Hello");
  await input.press("Enter");
  await expect.poll(() => sent?.thread_id).toBeTruthy();
  expect(sent).not.toHaveProperty("model_name");
  const stored = await page.evaluate(() =>
    Object.entries(localStorage).filter(
      ([key, value]) =>
        key === "deerflow.model-pick" ||
        key.startsWith("deerflow.model-pick.thread.") ||
        key.startsWith("deerflow.thread-model.") ||
        (key === "deerflow.local-settings" && value.includes("model_name")),
    ),
  );
  expect(stored).toEqual([]);
});

test("suggestions get a choice only while it is listed", async ({ page }) => {
  let sent: Record<string, unknown> | undefined;
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      sent = (
        route.request().postDataJSON() as { context: Record<string, unknown> }
      ).context;
      return handleRunStream(route);
    },
  });
  await page.route("**/api/suggestions/config", (route) =>
    route.fulfill({ json: { enabled: true, max_suggestions: 3 } }),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "deerflow.local-settings",
      JSON.stringify({ context: { model_name: "gone", mode: "pro" } }),
    ),
  );
  await serveModels(page, () => [usual, long]);
  await page.goto("/workspace/chats/new");
  const input = await fillMessage(page, "Hello");
  const requested = page.waitForRequest("**/api/threads/*/suggestions");
  await input.press("Enter");
  const body = (await requested).postDataJSON() as Record<string, unknown>;
  expect(sent?.model_name).toBe("gone");
  expect(body).not.toHaveProperty("model_name");
});

test("picking the default row ends the pick", async ({ page }) => {
  mockLangGraphAPI(page);
  // An older version's pick, adopted on the first list load.
  await page.addInitScript(() =>
    localStorage.setItem(
      "deerflow.local-settings",
      JSON.stringify({ context: { model_name: "long", mode: "pro" } }),
    ),
  );
  await serveModels(page, () => [usual, long]);
  await page.goto("/workspace/chats/new");
  const dialog = await openOptions(page);
  const field = dialog.getByRole("combobox", { name: "Model" });
  await expect(field).toHaveValue("long");
  await field.selectOption({ value: "usual" });
  await expect
    .poll(() =>
      page.evaluate(() => localStorage.getItem("deerflow.model-pick")),
    )
    .toBeNull();
  // The older key is never written.
  expect(
    await page.evaluate(() => localStorage.getItem("deerflow.local-settings")),
  ).toContain('"model_name":"long"');
});

test("a tab on an older version cannot change the pick", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Conversation",
        messages: [{ type: "ai", id: "ai-1", content: "Hello there." }],
      },
    ],
  });
  await serveModels(page, () => [usual, long]);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  let dialog = await openOptions(page);
  const field = dialog.getByRole("combobox", { name: "Model" });
  await field.selectOption({ value: "long" });
  await expect(field).toHaveValue("long");
  await page.keyboard.press("Escape");
  // What an older tab does: write the row it shows into the older keys.
  await page.evaluate((threadId) => {
    const writes: [string, string][] = [
      [
        "deerflow.local-settings",
        JSON.stringify({ context: { model_name: "usual", mode: "pro" } }),
      ],
      [`deerflow.thread-model.${threadId}`, "usual"],
    ];
    for (const [key, newValue] of writes) {
      localStorage.setItem(key, newValue);
      window.dispatchEvent(
        new StorageEvent("storage", {
          key,
          newValue,
          storageArea: localStorage,
        }),
      );
    }
  }, MOCK_THREAD_ID);
  dialog = await openOptions(page);
  await expect(dialog.getByRole("combobox", { name: "Model" })).toHaveValue(
    "long",
  );
});

test("a failed answer is written from its class @phone", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      value: {
        writeText: async (value: string) => {
          (window as unknown as { clipboardText: string }).clipboardText =
            value;
        },
      },
    });
  });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Draft a quote",
        messages: [
          { type: "human", id: "human-1", content: "Draft a quote" },
          {
            type: "ai",
            id: "ai-failed",
            content: "Stored words the page does not show.",
            additional_kwargs: {
              deerflow_error_fallback: true,
              error_type: "model_failure",
              error_reason: "did_not_answer",
            },
          },
        ],
      },
    ],
  });
  await serveModels(page, () => [usual, long]);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("Draft a quote").first()).toBeVisible();
  await expect(
    page.getByText(
      "No AI model can answer right now. Your message is kept here.",
    ),
  ).toBeVisible();
  await expect(
    page
      .getByTestId("model-failure")
      .getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  await expect(
    page.getByText("Stored words the page does not show."),
  ).toHaveCount(0);
  await page.getByTestId("model-failure").hover();
  await page.getByRole("button", { name: "Copy" }).last().click();
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as unknown as { clipboardText?: string }).clipboardText,
      ),
    )
    .toBe(
      "No AI model can answer right now. Your message is kept here. Ask an administrator.",
    );
});

test("an earlier failed turn copies its localized words", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      value: {
        writeText: async (value: string) => {
          (window as unknown as { clipboardText: string }).clipboardText =
            value;
        },
      },
    });
  });
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Draft a quote",
        messages: [
          { type: "human", id: "human-1", content: "Draft a quote" },
          {
            type: "ai",
            id: "ai-failed",
            content: "Stored words the page does not show.",
            additional_kwargs: {
              error_type: "model_failure",
              error_reason: "did_not_answer",
            },
          },
          { type: "human", id: "human-2", content: "Try once more" },
          { type: "ai", id: "ai-2", content: "Here is the quote." },
        ],
      },
    ],
  });
  await serveModels(page, () => [usual, long]);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const failure = page.getByTestId("model-failure");
  await failure.hover();
  await failure
    .locator("xpath=ancestor::*[contains(@class,'group/assistant-turn')][1]")
    .getByRole("button", { name: "Copy" })
    .click();
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as unknown as { clipboardText?: string }).clipboardText,
      ),
    )
    .toBe(
      "No AI model can answer right now. Your message is kept here. Ask an administrator.",
    );
});

test("an empty catalog explains itself @phone", async ({ page }) => {
  mockLangGraphAPI(page);
  await serveModels(page, () => []);
  await page.goto("/workspace/chats/new");
  const availability = page.getByTestId("model-availability");
  await expect(
    availability.getByText("No AI model is set up here yet."),
  ).toBeVisible();
  await expect(
    availability.getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  await expect(availability).not.toContainText("Ask an administrator.");
  await expect(page.getByRole("button", { name: "Reload models" })).toHaveCount(
    0,
  );
});

test("a send refused for no model says the same sentence until rows load", async ({
  page,
}) => {
  let refused = false;
  let releaseList!: () => void;
  const listHeld = new Promise<void>((resolve) => {
    releaseList = resolve;
  });
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      refused = true;
      await route.fulfill({
        status: 409,
        json: {
          detail: { code: "no_model", message: "Words the page never shows" },
        },
      });
    },
  });
  await page.route("**/api/models", async (route) => {
    // The list read after the refusal is held, so the refusal's own sentence
    // is what stands until a list with rows arrives.
    if (refused) await listHeld;
    await route.fulfill({
      json: { models: [usual], token_usage: { enabled: false } },
    });
  });
  await page.goto("/workspace/chats/new");
  const input = await fillMessage(page, "Hello");
  await input.press("Enter");
  const availability = page.getByTestId("model-availability");
  await expect(
    availability.getByText("No AI model is set up here yet."),
  ).toBeVisible();
  await expect(
    availability.getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  await expect(availability).not.toContainText("Ask an administrator.");
  await expect(page.getByText("Words the page never shows")).toHaveCount(0);
  await expect(page.getByTestId("composer-status")).toHaveCount(0);
  releaseList();
  await expect(page.getByTestId("model-availability")).toHaveCount(0);
});
