import { expect, test, type Page } from "@playwright/test";

import type { ServiceView } from "../../src/core/connections/types";
import { companySetupEn } from "../../src/core/i18n/locales/company-setup-en";
import { companySetupZh } from "../../src/core/i18n/locales/company-setup-zh";
import { adminService, answer, connection } from "../fixtures/connection-rows";

import { handleRunStream, mockLangGraphAPI } from "./utils/mock-api";
import { answerWho } from "./utils/who-can-see";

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
  await expect(rows(page)).toBeVisible(LOADED);
}

/** The page's first answers are in. A busy machine takes its time for that. */
const LOADED = { timeout: 15_000 };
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
  await expect(greeting).toBeVisible(LOADED);
  expect(written).toEqual([]);
});

const tool = (id: string, connected = false) =>
  adminService(
    id,
    0,
    connected ? { company: connection() } : { status: "off", company: null },
  );

async function setUp(
  page: Page,
  {
    services = [tool("sample-mail")] as ServiceView[],
    people = 1,
    telegram = { enabled: true, bots: "unavailable", reason: "off" } as Record<
      string,
      unknown
    >,
    provider = "Sample IT" as string | null,
    address = "/workspace/setup",
    /** False: an older server, which has no words for "Who can see what". */
    worded = true,
    told = undefined as Parameters<typeof answerWho>[1],
  } = {},
) {
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      firstPage: true,
      whereTextGoes: worded,
      seats: { allowed: 10, in_use: people },
      telegram,
      branding: {
        provider: {
          display_name: provider,
          support_url: "https://support.example.test",
        },
      },
    },
  });
  await page.route("**/api/connections", (route) =>
    route.fulfill({ json: answer(services) }),
  );
  await page.route("**/api/first-page/company**", (route) =>
    route.fulfill({ json: { away: false, people } }),
  );
  await answerWho(page, told);
  await page.goto(address);
  // Under Settings, where they are open, the page is hidden from its roles.
  await expect(page.locator("main h1")).toBeVisible(LOADED);
}

for (const [done, settings] of [
  ["Connect your company's tools", { services: [tool("sample-mail", true)] }],
  ["Add your people", { people: 2 }],
  ["Use it in", { telegram: { enabled: true, bots: "ready" } }],
] satisfies [string, Parameters<typeof setUp>[1]][])
  test(`only "${done}" done marks only that row`, async ({ page }) => {
    await setUp(page, settings);
    const all = page.getByRole("main").getByRole("button", {
      name: /Connect your company's tools|Add your people|Use it in/,
    });
    await expect(all).toHaveCount(3);
    await expect(
      all.filter({ hasText: done }).locator("svg.lucide-check"),
    ).toBeVisible();
    await expect(all.locator("svg.lucide-check")).toHaveCount(1);
    await expect(page.getByText("Everything here is in use.")).toHaveCount(0);
  });

test("the row to who can see what opens it in the server's words", async ({
  page,
}) => {
  await setUp(page);
  await page
    .getByRole("main")
    .getByRole("button", { name: /Who can see what/ })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("heading", { name: "Others who get something" }),
  ).toBeVisible();
  await expect(dialog).toContainText(
    "Hostwell can read what is kept there, chats included.",
  );
});

test("an installation without a provider's name says your service provider, also with an older server", async ({
  page,
}) => {
  await setUp(page, { provider: null, worded: false });
  await expect(
    page.getByRole("main").getByRole("button", { name: /Who can see what/ }),
  ).toBeVisible();
  // Without a name there is nobody to lead to, as the released pages have it.
  await expect(
    page.getByRole("main").getByRole("link", { name: /^Help, and what/ }),
  ).toHaveCount(0);
  await page
    .getByRole("main")
    .getByRole("button", { name: /Who can see what/ })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(
    "On a server that your service provider runs for your company alone. Your service provider can read what is kept there, chats included.",
  );
  await expect(dialog).not.toContainText("undefined");
  await expect(dialog).not.toContainText("null");
});

const NOTE = { kind: "note", text: "A sentence." };

test.describe("in Chinese", () => {
  test.use({ locale: "zh-CN" });

  test("the page for setting up", async ({ page }) => {
    await setUp(page);
    const main = page.getByRole("main");
    await expect(
      main.getByRole("heading", { name: companySetupZh.title("HartMesh") }),
    ).toBeVisible();
    for (const text of [
      companySetupZh.intro,
      companySetupZh.tools,
      companySetupZh.people,
      companySetupZh.goodToKnow,
      companySetupZh.whoTitle,
      companySetupZh.help,
      companySetupZh.putAway,
    ])
      await expect(main).toContainText(text);
    await expect(main).not.toContainText(companySetupEn.people);
  });

  test("who can see what is asked for in the reader's language", async ({
    page,
  }) => {
    await setUp(page, {
      address: "/workspace/setup?settings=who",
      told: (language) => ({
        parts: [{ id: "chats", title: `Told in ${language}`, blocks: [NOTE] }],
      }),
    });
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByRole("heading", { name: companySetupZh.whoTitle }),
    ).toBeVisible();
    // A first visit begins in English until the reader's language is there, and
    // may ask in it: what stands in the end counts.
    await expect(
      dialog.getByRole("heading", { name: "Told in zh-CN" }),
    ).toBeVisible();
    await expect(dialog).not.toContainText("Told in en-US");
  });

  test("who can see what with an older server", async ({ page }) => {
    await setUp(page, {
      address: "/workspace/setup?settings=who",
      worded: false,
    });
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByRole("heading", { name: companySetupZh.whoTitle }),
    ).toBeFocused();
    for (const text of [
      companySetupZh.who.chats,
      companySetupZh.who.chatsText.administrator,
      companySetupZh.who.kept,
      companySetupZh.who.keptByProvider("Sample IT"),
      companySetupZh.who.models,
      companySetupZh.who.modelsText("HartMesh"),
    ])
      await expect(dialog).toContainText(text);
    await expect(dialog).not.toContainText(companySetupEn.who.chats);
  });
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
