import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, type Page, test } from "@playwright/test";

import { read, row } from "../fixtures/ai-models";
import { RELAY, whereAnswer } from "../fixtures/model-companies";

import { mockAIModels } from "./utils/ai-models";
import { serve } from "./utils/chat-options";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
import { expectNothingCut } from "./utils/nothing-cut";
import { expectPressableTarget } from "./utils/pressable-target";

const answers = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/where_text_goes_answers.v1.json"),
    "utf-8",
  ),
);
const settings = (page: Page) =>
  page.locator("[role=dialog].settings-navigation");
const models = (page: Page) =>
  settings(page).getByRole("heading", { name: "The AI models" });

async function answer(page: Page, body = answers.who_administrator) {
  await page.route("**/api/who-can-see?*", (route) =>
    route.fulfill({ json: body }),
  );
}
async function open(page: Page, address: string) {
  mockLangGraphAPI(page, {
    threads: [],
    features: { firstPage: true, whereTextGoes: true },
  });
  await mockAIModels(page, {
    read: read([row("Slim", { default: true })]),
    where: whereAnswer({ Slim: { ways: [[RELAY]] } }),
  });
  await answer(page);
  await page.goto(address);
}

for (const large of [false, true])
  test(`all of the page can be read at 320 px${large ? " with large text" : ""} @phone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await open(page, "/workspace/chats/new?settings=who");
    if (large)
      await page.addStyleTag({
        content: "html { font-size: 200% !important; }",
      });
    await expect(models(page)).toBeVisible();
    await expectNothingCut(page);
    const last = settings(page).getByText(/^A record for finding faults/);
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport();
  });

test("from AI models to its part here and back @phone", async ({ page }) => {
  await open(page, "/workspace/chats/new?settings=aiModels");
  const lead = settings(page)
    .getByRole("button", { name: /^Who can see what What everyone/ })
    .last();
  await expectPressableTarget(lead, 44);
  await lead.click();
  await expect(models(page)).toBeFocused();
  await expect(models(page)).toBeInViewport();
  await page.goBack();
  await expect(
    settings(page).getByRole("switch", { name: "Slim" }),
  ).toBeVisible();
  await page.goForward();
  await settings(page).getByRole("button", { name: "Open AI models" }).click();
  await expect(
    settings(page).getByRole("switch", { name: "Slim" }),
  ).toBeVisible();
  await page.goBack();
  await expect(models(page)).toBeVisible();
});

test("from the options of a chat and back to them @phone", async ({ page }) => {
  await serve(page);
  await answer(page, answers.who_person);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const options = page.getByTestId("composer-options");
  await options.click();
  const link = page.getByRole("button", { name: "Who can see what" });
  await link.focus();
  await page.keyboard.press("Enter");
  await expect(models(page)).toBeFocused();
  await expect(
    page.getByRole("dialog", { name: "Options for this chat" }),
  ).toHaveCount(0);
  await page.goBack();
  await expect(settings(page)).toHaveCount(0);
  expect(new URL(page.url()).pathname).toBe(
    `/workspace/chats/${MOCK_THREAD_ID}`,
  );
  await expect(options).toBeFocused();
});

for (const about of ["models", "people"] as const)
  test(`from an answer of the AI on ${about} and back to it @phone`, async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      features: { firstPage: true, whereTextGoes: true },
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Shelves",
          messages: [
            { type: "human", id: "ask", content: "Who gets this?" },
            {
              type: "ai",
              id: "look",
              content: "",
              tool_calls: [
                { id: "call", name: "who_can_see_what", args: { about } },
              ],
            },
            {
              type: "tool",
              id: "facts",
              tool_call_id: "call",
              name: "who_can_see_what",
              content: "The facts.",
              artifact: { who_can_see: { part: about } },
            },
            { type: "ai", id: "answer", content: "Birch Example gets it." },
          ],
        },
      ],
    });
    await answer(page, answers.who_person);
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const open = page.getByRole("button", { name: 'Open "Who can see what"' });
    await expect(page.getByText("Birch Example gets it.")).toBeVisible();
    await expect(open).toBeVisible();
    const [text, button] = await Promise.all([
      page.getByText("Birch Example gets it.").boundingBox(),
      open.boundingBox(),
    ]);
    expect(button!.y).toBeGreaterThan(text!.y);
    await expectPressableTarget(open, 36);
    await open.focus();
    await page.keyboard.press("Enter");
    await expect(
      about === "models"
        ? models(page)
        : settings(page).getByRole("heading", { name: "Who can see what" }),
    ).toBeFocused();
    await page.goBack();
    await expect(settings(page)).toHaveCount(0);
    await expect(open).toBeFocused();
  });
