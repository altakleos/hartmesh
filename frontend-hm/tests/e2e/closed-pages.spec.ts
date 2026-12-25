/**
 * While the server offers neither the new chat's rows nor the pages on
 * recipients, the web client is the released one.
 *
 * `fixtures/closed-pages` was recorded on the release line without this work. If
 * another change alters these screens on purpose, record again with
 * `RECORD_AS_BEFORE=1` and check that the difference is that change alone.
 */
import { expect, test, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { zhCN } from "../../src/core/i18n/locales/zh-CN";
import { providerOnly } from "../fixtures/ai-models";
import { adminService, answer } from "../fixtures/connection-rows";

import { mockAIModels } from "./utils/ai-models";
import { asBefore } from "./utils/as-before";
import { mockLangGraphAPI, type MockAPIOptions } from "./utils/mock-api";

const NOW = "2026-12-20T10:00:00Z";
const NEW = "/workspace/chats/new";

test.use({ timezoneId: "UTC", viewport: { width: 1280, height: 900 } });

const model = (name: string, display_name: string, thinks: boolean) => ({
  id: name,
  name,
  model: name,
  display_name,
  supports_thinking: thinks,
});
const MODELS = [
  model("lumen-4-flash", "Lumen 4 Flash", true),
  model("orbit-5", "Orbit 5", false),
];

const OPEN: MockAPIOptions["features"] = {
  firstPage: true,
  whereTextGoes: true,
  chatModelChoice: true,
};

type Words = typeof enUS;
type Told = (part: string) => Promise<void>;

const settings = (page: Page) =>
  page.locator("[role=dialog].settings-navigation");
const row = (page: Page, name: string) =>
  settings(page).getByRole("navigation").getByRole("button", { name });

const visits: Record<
  string,
  (page: Page, words: Words, told: Told) => Promise<void>
> = {
  async "a new chat"(page, words, told) {
    await page.goto(NEW);
    await told("the new chat");
    const { composer } = words;
    const [options] = composer.answering("|").split("|");
    await page.getByRole("button", { name: options }).click();
    await told("the window of the model button");
    await page.getByRole("radio", { name: composer.quick }).click();
    await page.keyboard.press("Escape");
    await told("another thinking time");
    await page.getByRole("textbox").first().fill("Hello");
    const sent = page.waitForRequest(/\/runs\/stream/);
    await page.keyboard.press("Enter");
    await sent;
    await page.waitForURL(/chats\/(?!new)/);
    // Read back, not as it streams: the mock's answer and its history give one
    // message two ids, and which of the two shows depends on the moment.
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
    await page.reload();
    await told("the conversation");
  },
  async Settings(page, words, told) {
    await page.goto(`${NEW}?settings=list`);
    await told("the list and Account");
    for (const section of [
      "appearance",
      "notification",
      "channels",
      "memory",
      "about",
      "people",
      // No section, so it opens Account.
      "who",
    ]) {
      await page.goto(`${NEW}?settings=${section}`);
      await told(section);
    }
  },
  async "AI models"(page, words, told) {
    await page.goto(`${NEW}?settings=aiModels`);
    await expect(row(page, words.aiModels.section)).toBeVisible();
    await told("the page");
    await settings(page).getByRole("switch", { name: "Quarry Max" }).click();
    await told("the question before a model is switched off");
    await page
      .getByRole("dialog")
      .last()
      .getByRole("button")
      // In Chinese the window's own button is called the same and comes last.
      .filter({ hasText: /Switch off|关闭/ })
      .first()
      .click();
    await told("the model switched off");
    await settings(page).getByRole("switch", { name: "Quarry Max" }).click();
    await told("the model switched on");
  },
  async "a company key"(page, words, told) {
    await page.goto(`${NEW}?settings=aiModels`);
    const press = (name: string | RegExp) =>
      settings(page).getByRole("button", { name }).first().click();
    await press(/Your company's own keys|你公司自己的密钥/);
    await told("the keys");
    await press(/Add a key|添加密钥/);
    await told("the model providers");
    await press("Relayco");
    await told("the key editor");
    await settings(page)
      .locator('input[type="password"]')
      .fill("prefix-quartz-0000");
    await press(/Check the key|检查密钥/);
    await expect(settings(page).getByRole("checkbox").first()).toBeVisible();
    await told("the models of the key");
  },
  async "connecting for the company"(page, words, told) {
    await page.goto(`${NEW}?settings=connections`);
    await told("Connections");
    await page.goto(`${NEW}?settings=connections&connections_page=company`);
    await told("the company's connections");
    await settings(page)
      .getByRole("listitem")
      .filter({ hasText: "Sample Mail" })
      .getByRole("button")
      .first()
      .click();
    await told("pressed Sample Mail");
  },
  async "an address that isn't there"(page, words, told) {
    const response = await page.goto("/workspace/setup");
    expect(response?.status()).toBe(404);
    await told("the page");
  },
};

async function prepare(page: Page, locale: string, url: string) {
  page.setDefaultTimeout(30_000);
  await page.clock.setFixedTime(NOW);
  await page.context().addCookies([{ name: "locale", value: locale, url }]);
  mockLangGraphAPI(page, {
    threads: [],
    models: MODELS,
    features: {
      branding: { provider: { display_name: "Northwind" } },
      // For seeing the comparison fail; never set in a normal run.
      ...(process.env.GATES_OPEN && OPEN),
    },
  });
  const gateway = await mockAIModels(page, { read: providerOnly() });
  await page.route("**/api/ai-models", (route) =>
    route.fulfill({
      json: {
        ...gateway.read,
        rows: gateway.read.rows.map((row) => ({
          ...row,
          switched_off: row.switched_off && {
            ...row.switched_off,
            by: "Ann Birch",
          },
        })),
      },
    }),
  );
  await page.route("**/api/provider-keys/catalog", (route) =>
    route.fulfill({
      json: {
        providers: [
          {
            id: "relayco",
            name: "Relayco",
            picture: null,
            letter: "R",
            verified: null,
            untested: false,
            passes_on: true,
            key: {
              starts_with: ["prefix-"],
              found: {
                en: "Create one in your account.",
                zh: "在账户中创建。",
              },
              page: "https://relayco.example/",
            },
          },
        ],
      },
    }),
  );
  await page.route("**/api/company-model-keys/check*", (route) =>
    route.fulfill({
      json: {
        first: false,
        models: ["Blue", "Amber"].map((name) => ({
          id: name.toLowerCase(),
          name,
          offered: name === "Blue",
          off: false,
          logo: { picture: null, letter: name[0] },
        })),
      },
    }),
  );
  await page.route(/\/api\/connections(?:\?|$)/, (route) =>
    route.fulfill({
      json: answer([
        adminService("sample-mail", 0, {}),
        adminService("sample-desk", 0, { enabled: false } as never),
      ]),
    }),
  );
}

for (const [locale, words] of Object.entries({ "en-US": enUS, "zh-CN": zhCN }))
  for (const [name, visit] of Object.entries(visits))
    test(`says and asks what was released, ${locale}: ${name}`, async ({
      page,
      baseURL,
    }) => {
      test.setTimeout(180_000);
      await prepare(page, locale, baseURL!);
      await asBefore(
        page,
        "closed-pages",
        `${name}.${locale}`,
        (told) => visit(page, words, told),
        { detail: true },
      );
    });

test("without an answer on the features a new chat is the released one", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(120_000);
  await prepare(page, "en-US", baseURL!);
  await page.route("**/api/features", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await asBefore(
    page,
    "closed-pages",
    "features-unread.en-US",
    async (told) => {
      for (const address of [NEW, `${NEW}?settings=who`]) {
        await page.goto(address);
        // Two more tries of the features, with their pauses.
        await page.waitForTimeout(6000);
        await told(address);
      }
    },
    { detail: true },
  );
});
