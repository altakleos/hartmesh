import { expect, test } from "@playwright/test";

import { key, MODEL_PROVIDERS, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { chooseConversationAction } from "./utils/conversation-menu";
import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_THREAD_ID,
  MOCK_SIDECAR_THREAD_ID,
} from "./utils/mock-api";

const first = {
  id: "first",
  name: "first",
  model: "first",
  display_name: "First available",
  supports_thinking: false,
};
const preferred = {
  id: "preferred",
  name: "preferred",
  model: "preferred",
  display_name: "Agent preferred",
  supports_thinking: true,
};

// A saved choice goes out unchanged even when unlisted; mode tracks the
// displayed row (choice, then agent model, then row one).
for (const scenario of [
  {
    saved: "first",
    agentDefault: "preferred",
    expected: "first",
    thinking: false,
  },
  {
    saved: "removed",
    agentDefault: "preferred",
    expected: "removed",
    thinking: true,
  },
  {
    saved: "removed",
    agentDefault: "also-removed",
    expected: "removed",
    thinking: false,
  },
]) {
  test(`submits ${scenario.expected} for saved ${scenario.saved} and agent default ${scenario.agentDefault}`, async ({
    page,
  }) => {
    let submitted: Record<string, unknown> | undefined;
    let releaseAgent!: () => void;
    const agentReady = new Promise<void>((resolve) => {
      releaseAgent = resolve;
    });
    mockLangGraphAPI(page, {
      agents: [{ name: "catalog-agent", model: scenario.agentDefault }],
      runStreamHandler: async (route) => {
        submitted = (
          route.request().postDataJSON() as { context: Record<string, unknown> }
        ).context;
        return handleRunStream(route);
      },
    });
    await page.addInitScript(
      ({ saved }) => {
        localStorage.setItem(
          "deerflow.local-settings",
          JSON.stringify({ context: { mode: "pro" } }),
        );
        localStorage.setItem("deerflow.model-pick", saved);
      },
      { saved: scenario.saved },
    );
    await page.route("**/api/models", (route) =>
      route.fulfill({
        json: { models: [first, preferred], token_usage: { enabled: false } },
      }),
    );
    await page.route("**/api/agents/catalog-agent", async (route) => {
      await agentReady;
      await route.fulfill({
        json: { name: "catalog-agent", model: scenario.agentDefault },
      });
    });
    await page.goto("/workspace/agents/catalog-agent/chats/new");
    const input = page.getByPlaceholder("Type your message");
    await expect(input).toBeVisible();
    await input.fill("Use the currently available model");
    if (scenario.saved === "removed") {
      await expect(page.getByTestId("model-availability")).toContainText(
        "Loading models",
      );
      await input.press("Enter");
      await expect(input).toHaveValue("Use the currently available model");
      expect(submitted).toBeUndefined();
    }
    releaseAgent();
    await expect(page.getByTestId("model-availability")).toBeHidden();
    await input.press("Enter");
    await expect.poll(() => submitted?.model_name).toBe(scenario.expected);
    expect(submitted?.mode).toBe(scenario.thinking ? "pro" : "flash");
    expect(submitted?.thinking_enabled).toBe(scenario.thinking);
  });
}

test("preserves an empty-catalog draft and sends it after a key save refreshes models", async ({
  page,
}) => {
  let enabled = false;
  let tested = 0;
  const runs: Record<string, unknown>[] = [];
  mockLangGraphAPI(page, {
    runStreamHandler: async (route) => {
      runs.push(route.request().postDataJSON() as Record<string, unknown>);
      return handleRunStream(route);
    },
  });
  await page.route("**/api/models", (route) =>
    route.fulfill({
      json: { models: enabled ? [first] : [], token_usage: { enabled: false } },
    }),
  );
  // No model yet: "AI models" leads to the company's keys from its notice.
  const state = await mockAIModels(page, { read: read([]) });
  const provider = "relayco";
  const entry = {
    ...MODEL_PROVIDERS[provider],
    id: provider,
    untested: false,
    passes_on: true,
    key: { starts_with: [], found: null, page: null },
  };
  await page.route("**/api/provider-keys/catalog", (route) =>
    route.fulfill({ json: { providers: [entry] } }),
  );
  const keysURL = "**/api/company-model-keys";
  await page.route(`${keysURL}/check*`, (route) => {
    tested++;
    return route.fulfill({
      json: {
        first: false,
        models: [
          {
            id: first.id,
            name: first.display_name,
            offered: false,
            off: false,
            logo: { picture: null, letter: "F" },
          },
        ],
      },
    });
  });
  await page.route(`${keysURL}*`, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().postDataJSON()).toEqual({
      provider,
      key: "SYNTHETIC-TEST-KEY-A245",
      models: [first.id],
    });
    enabled = true;
    const saved = {
      id: "k1",
      provider,
      address: null,
      last_four: "A245",
      version: 1,
      models: [first.id],
      added_at: "2026-11-25T10:00:00Z",
      first: false,
      readable: true,
      address_changed: false,
    };
    state.keys = [saved];
    state.read = read(
      [row(first.name, { default: true, asked: [key(saved.id, provider)] })],
      { keys: [{ id: saved.id, state: "working" }] },
    );
    const result = { id: first.id, ok: true };
    return route.fulfill({
      contentType: "application/x-ndjson",
      body: [result, { id: saved.id, results: [result] }]
        .map((item) => JSON.stringify(item) + "\n")
        .join(""),
    });
  });
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await expect(
    page
      .getByTestId("model-availability")
      .getByText("No AI model is set up here yet."),
  ).toBeVisible();
  await expect(
    page
      .getByTestId("model-availability")
      .getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  await input.fill("Keep this draft until a model is available");
  await input.press("Enter");
  await expect(input).toHaveValue("Keep this draft until a model is available");
  expect(runs).toHaveLength(0);
  // Settings and the restored draft share the mounted model observer.
  await page.goto("/workspace/chats/new?settings=providerKeys");
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await dialog.getByRole("button", { name: "Add a key", exact: true }).click();
  await dialog.getByRole("button", { name: entry.name }).click();
  await dialog
    .locator('input[type="password"]')
    .fill("SYNTHETIC-TEST-KEY-A245");
  await dialog.getByRole("button", { name: "Check the key" }).click();
  await dialog.getByRole("checkbox", { name: /First available/ }).check();
  expect(enabled).toBe(false);
  await dialog
    .getByRole("button", { name: "Add 1 model", exact: true })
    .click();
  await expect(dialog.getByText(/A245/)).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page.getByTestId("model-availability")).toBeHidden();
  await expect(input).toHaveValue("Keep this draft until a model is available");
  await input.press("Enter");
  await expect.poll(() => runs.length).toBe(1);
  // Nothing was picked: the server's default answers.
  expect(runs[0]?.context as Record<string, unknown>).not.toHaveProperty(
    "model_name",
  );
  expect(tested).toBe(1);
});

test("distinguishes a failed catalog from empty and keeps the draft through retry", async ({
  page,
}) => {
  let fail = true;
  mockLangGraphAPI(page);
  await page.route("**/api/models", (route) =>
    route.fulfill(
      fail
        ? { status: 503, json: { detail: "Unavailable" } }
        : { json: { models: [first], token_usage: { enabled: false } } },
    ),
  );
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await input.fill("Retain on failed model load");
  await expect(page.getByTestId("model-availability")).toContainText(
    "Models could not be loaded",
  );
  await expect(page.getByTestId("model-availability")).not.toContainText(
    "No AI model is set up here yet",
  );
  await input.press("Enter");
  await expect(input).toHaveValue("Retain on failed model load");
  fail = false;
  await page
    .getByRole("button", { name: "Reload models", exact: true })
    .click();
  await expect(page.getByTestId("model-availability")).toBeHidden();
  await expect(input).toHaveValue("Retain on failed model load");
});

test("allows goal status and clear with no models but preserves a new goal draft", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Existing conversation",
        messages: [],
      },
    ],
  });
  let writes = 0;
  let deletes = 0;
  await page.route("**/api/models", (route) =>
    route.fulfill({ json: { models: [], token_usage: { enabled: false } } }),
  );
  await page.route("**/api/threads/*/goal", (route) => {
    if (route.request().method() === "PUT") writes++;
    if (route.request().method() === "DELETE") deletes++;
    return route.fulfill({ json: { goal: null } });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(
    page
      .getByTestId("model-availability")
      .getByText("No AI model is set up here yet."),
  ).toBeVisible();
  await expect(
    page
      .getByTestId("model-availability")
      .getByRole("button", { name: "Open AI models" }),
  ).toBeVisible();
  const input = page.getByPlaceholder("Type your message");
  await input.fill("/goal");
  await input.press("Escape");
  await input.press("Enter");
  await expect(input).toHaveValue("");
  await input.fill("/goal clear");
  await input.press("Enter");
  await expect.poll(() => deletes).toBe(1);
  await expect(input).toHaveValue("");
  await input.fill("/goal Build the report");
  await input.press("Enter");
  await expect(input).toHaveValue("/goal Build the report");
  expect(writes).toBe(0);
});

test("preserves a side-chat draft with no models and submits its resolved fallback after retry", async ({
  page,
}) => {
  let fail = true;
  let submitted: Record<string, unknown> | undefined;
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Main conversation",
        messages: [
          {
            type: "ai",
            id: "parent-ai",
            content: "A synthetic parent answer.",
          },
        ],
      },
      {
        thread_id: MOCK_SIDECAR_THREAD_ID,
        title: "Side conversation",
        metadata: { deerflow_sidecar: true, parent_thread_id: MOCK_THREAD_ID },
        messages: [
          { type: "ai", id: "side-ai", content: "A synthetic side answer." },
        ],
      },
    ],
    runStreamHandler: async (route) => {
      submitted = (
        route.request().postDataJSON() as { context: Record<string, unknown> }
      ).context;
      return handleRunStream(route);
    },
  });
  await page.route("**/api/models", (route) =>
    route.fulfill(
      fail
        ? { status: 503, json: { detail: "Unavailable" } }
        : { json: { models: [first], token_usage: { enabled: false } } },
    ),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await chooseConversationAction(page, "sidecar-header-trigger");
  const panel = page.getByTestId("sidecar-panel");
  const input = page.getByPlaceholder(/deeper follow-up/i);
  await expect(panel.getByTestId("sidecar-model-availability")).toContainText(
    "Models could not be loaded",
  );
  await input.fill("Keep the side draft");
  await input.press("Enter");
  await expect(input).toHaveValue("Keep the side draft");
  expect(submitted).toBeUndefined();
  fail = false;
  await panel
    .getByRole("button", { name: "Reload models", exact: true })
    .click();
  await expect(panel.getByTestId("sidecar-model-availability")).toBeHidden();
  await expect(input).toHaveValue("Keep the side draft");
  await input.press("Enter");
  await expect.poll(() => submitted?.thread_id).toBe(MOCK_SIDECAR_THREAD_ID);
  // The row shown is not a pick: no model name is sent for it.
  expect(submitted).not.toHaveProperty("model_name");
  expect(submitted?.mode).toBe("flash");
});

for (const role of ["admin", "user"]) {
  test(`side chat refused after the last model disappears for ${role}`, async ({
    page,
  }) => {
    let refused = false;
    let release!: () => void;
    const paused = new Promise<void>((resolve) => {
      release = resolve;
    });
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Morning",
          messages: [{ type: "ai", id: "main", content: "Welcome." }],
        },
        {
          thread_id: MOCK_SIDECAR_THREAD_ID,
          title: "Notes",
          metadata: {
            deerflow_sidecar: true,
            parent_thread_id: MOCK_THREAD_ID,
          },
          messages: [{ type: "ai", id: "side", content: "Notes here." }],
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
    await page.route("**/api/models", async (route) => {
      if (refused) await paused;
      await route.fulfill({
        json: { models: [first], token_usage: { enabled: false } },
      });
    });
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "account",
          email: "reader@example.test",
          system_role: role,
          needs_setup: false,
        },
      }),
    );
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    await expect(page.getByPlaceholder("Type your message")).toBeVisible();
    const session = page.waitForResponse("**/api/v1/auth/me");
    await page.evaluate(() =>
      document.dispatchEvent(new Event("visibilitychange")),
    );
    await session;
    await chooseConversationAction(page, "sidecar-header-trigger");
    const panel = page.getByTestId("sidecar-panel");
    const input = panel.getByPlaceholder(/deeper follow-up/i);
    await expect(input).toBeVisible();
    await input.fill("Side question");
    await input.press("Enter");
    const status = panel.getByTestId("sidecar-model-availability");
    await expect(status).toContainText("No AI model is set up here yet.");
    await expect(
      status.getByRole("button", { name: "Open AI models" }),
    ).toHaveCount(role === "admin" ? 1 : 0);
    await expect(page.getByText(/Ask an administrator\./)).toHaveCount(
      role === "admin" ? 0 : 1,
    );
    await expect(page.getByText(/Internal reason/)).toHaveCount(0);
    await expect(input).toHaveValue("Side question");
    release();
    await expect(status).toHaveCount(0);
  });
}
