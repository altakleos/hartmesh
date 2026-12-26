import { expect, test, type Page } from "@playwright/test";

import { handleRunStream, mockLangGraphAPI } from "./utils/mock-api";

const words = (en: string) => ({ en, zh: `${en}中` });

const KINDS = {
  ask: {
    key: "pack:work",
    id: "work",
    does: "ask",
    title: words("Describe your week"),
    question: words("What fills your week?"),
  },
  write: {
    key: "pack:letter",
    id: "letter",
    does: "write",
    title: words("Draft a letter"),
    message: words("Draft a letter to "),
  },
  attach: {
    key: "pack:photo",
    id: "photo",
    does: "attach",
    title: words("A photo"),
  },
  speak: {
    key: "pack:voice",
    id: "voice",
    does: "speak",
    title: words("Talk"),
  },
  chat_app: { key: "pack:apps", id: "apps", does: "chat_app" },
};

type Row = (typeof KINDS)[keyof typeof KINDS];

const slack = {
  provider: "slack",
  display_name: "Slack",
  enabled: true,
  configured: true,
  running: true,
  auth_mode: "",
  connection_status: "not_connected",
  credential_fields: [],
};

/** A browser that hears one sentence. */
function dictation() {
  class Recognition {
    onstart?: () => void;
    onend?: () => void;
    onresult?: (event: unknown) => void;
    start() {
      this.onstart?.();
      this.onresult?.({
        resultIndex: 0,
        results: [
          Object.assign([{ transcript: "Water the beds" }], { isFinal: true }),
        ],
      });
    }
    abort() {
      this.onend?.();
    }
    stop() {
      this.onend?.();
    }
  }
  Object.defineProperty(window, "SpeechRecognition", { value: Recognition });
}

async function newChat(
  page: Page,
  {
    list = [KINDS.write] as Row[],
    apps = () => [slack] as (typeof slack)[],
    answered = () => Promise.resolve(),
    replied = true,
    company = null as object | null,
  } = {},
) {
  mockLangGraphAPI(page, { features: { firstPage: true } });
  await page.route("**/api/channels/providers", (route) =>
    route.fulfill({ json: { enabled: true, providers: apps() } }),
  );
  await page.route("**/api/v1/auth/preferences", (route) =>
    route.fulfill({ json: { first_reply_completed: replied } }),
  );
  await page.route("**/api/first-page?**", async (route) => {
    await answered();
    await route.fulfill({ json: { rows: list, company } });
  });
  await page.route("**/api/first-page/seen", (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.goto("/workspace/chats/new");
}

const rows = (page: Page) => page.getByTestId("new-chat-starters");
const box = (page: Page) => page.locator("textarea[name='message']");

for (const [width, height] of [
  [360, 720],
  [768, 1024],
  [1280, 800],
] as const)
  for (const locale of ["en-US", "zh-CN"] as const)
    test.describe(`every kind at ${width} px in ${locale}`, () => {
      const touch = width < 800;
      test.use({ viewport: { width, height }, locale, hasTouch: touch });
      const said = (value: { en: string; zh: string }) =>
        locale === "zh-CN" ? value.zh : value.en;

      for (const kind of Object.keys(KINDS) as (keyof typeof KINDS)[])
        test(`${kind} does what it says`, async ({ page }) => {
          const row = KINDS[kind];
          await page.addInitScript(dictation);
          await newChat(page, { list: [row] });
          const button = rows(page).getByRole("button");
          await expect(button).toHaveCount(1);
          if (touch) await button.tap();
          else await button.click();
          if ("question" in row)
            await expect(
              page.getByRole("heading", { name: said(row.question) }),
            ).toBeVisible();
          if ("message" in row)
            await expect(box(page)).toHaveValue(said(row.message));
          if (kind === "attach")
            await expect(page.getByRole("dialog").first()).toBeVisible();
          if (kind === "speak")
            await expect(box(page)).toHaveValue("Water the beds");
          if (kind === "chat_app")
            await expect(page.getByRole("dialog").first()).toBeVisible();
        });
    });

test("greets again after a first answer that failed", async ({ page }) => {
  await newChat(page, { replied: false });
  const written: unknown[] = [];
  page.on("request", (request) => {
    if (
      request.url().includes("/api/v1/auth/preferences") &&
      request.method() !== "GET"
    )
      written.push(request.postDataJSON());
  });
  await page.route("**/runs/stream", (route) =>
    route.fulfill({ status: 500, json: { detail: "No answer" } }),
  );
  const greeting = page.getByRole("heading", { level: 1, name: /^Welcome/ });
  await expect(greeting).toBeVisible();
  await box(page).fill("Review the schedule.");
  const refused = page.waitForResponse("**/runs/stream");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await refused;
  await page.goto("/workspace/chats/new");
  await expect(greeting).toBeVisible();
  expect(written).toEqual([]);
});

test("an answer that was given ends the greeting", async ({ page }) => {
  // The other side of the failed answer: the same page, and an answer.
  await newChat(page, { replied: false });
  await page.route("**/runs/stream", (route) => handleRunStream(route));
  await expect(
    page.getByRole("heading", { level: 1, name: /^Welcome/ }),
  ).toBeVisible();
  await box(page).fill("Review the schedule.");
  const saved = page.waitForRequest(
    (request) =>
      request.url().includes("/api/v1/auth/preferences") &&
      request.method() === "PATCH",
  );
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await saved;
});
