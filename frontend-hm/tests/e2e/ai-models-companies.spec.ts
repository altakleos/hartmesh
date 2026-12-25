import { expect, type Page, test } from "@playwright/test";

import { read, row } from "../fixtures/ai-models";
import {
  company,
  ICE,
  NEWCOMER,
  RELAY,
  STEADY,
  whereAnswer,
} from "../fixtures/model-companies";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";
import { expectNothingCut } from "./utils/nothing-cut";
import { expectPressableTarget } from "./utils/pressable-target";

const LONG = "Lumen Extended Reasoning Preview 4 Flash";
const LONG_COMPANY = company("Northwind Regional Hosting Partners Group", {
  based_in: NEWCOMER.based_in,
  owner_in: ICE,
});
const COSTLY = {
  step: "times",
  times: "7",
  costly: true,
  prices_of: "2026-01-02",
};

async function open(page: Page, largeText = false) {
  mockLangGraphAPI(page, {
    threads: [],
    features: { whereTextGoes: true },
  });
  const heading = { good_for: "most_work" };
  const gateway = await mockAIModels(page, {
    read: read([
      row("Slim", { default: true, ...heading }),
      row("Plain", { people_last_30_days: 4, ...heading }),
      row("Bold", { display_name: LONG, on: false, answering: false }),
    ]),
    where: whereAnswer(
      {
        Slim: {
          ways: [[RELAY]],
          cost: { step: "same", times: "1", costly: false, prices_of: null },
        },
        Plain: { ways: [[RELAY, STEADY]], drops: [STEADY] },
        Bold: {
          ways: [[RELAY, LONG_COMPANY]],
          adds: [LONG_COMPANY],
          cost: COSTLY,
        },
      },
      { state: "anywhere" },
    ),
  });
  await page.goto("/workspace/chats/new?settings=providerKeys");
  const settings = page.locator("[role=dialog].settings-navigation");
  await expect(settings.getByRole("switch", { name: LONG })).toBeVisible();
  if (largeText)
    await page.addStyleTag({ content: "html { font-size: 200% !important; }" });
  return { gateway, settings };
}

for (const large of [false, true])
  test(`a model's name opens its details, and its switch asks${large ? " with large text" : ""} @phone`, async ({
    page,
  }) => {
    const { gateway, settings } = await open(page, large);
    await expectNothingCut(page);
    const name = settings.getByRole("button", { name: `About ${LONG}` });
    await expectPressableTarget(name, 44);
    await expectPressableTarget(
      settings.getByRole("button", { name: "About Slim" }),
      44,
    );
    // The number precedes the control, and is read out as words.
    const row = settings
      .getByRole("listitem")
      .filter({ has: page.getByRole("switch", { name: LONG }) });
    await expect(row).toContainText("Chats go to Relayco and Northwind");
    await expect(row).toContainText(
      "Costs about 7 times as much as the default model",
    );
    const number = (await row.getByText("7×").boundingBox())!;
    const button = (await row.getByRole("switch").boundingBox())!;
    expect(number.x + number.width).toBeLessThanOrEqual(button.x);
    await name.focus();
    await page.keyboard.press("Enter");
    const details = page.getByRole("dialog", { name: LONG });
    await expect(details).toContainText("It is switched off now.");
    // The window scrolls to its last line.
    const prices = details.getByText("Prices as of January 2, 2026.");
    await prices.scrollIntoViewIfNeeded();
    await expect(prices).toBeInViewport({ ratio: 1 });
    await expectNothingCut(page);
    await page.keyboard.press("Escape");
    await expect(name).toBeFocused();

    const control = settings.getByRole("switch", { name: LONG });
    await control.focus();
    await page.keyboard.press("Space");
    const question = page.getByRole("dialog", { name: `Switch ${LONG} on?` });
    await expect(question).toContainText(
      "Everyone's chats can then go to Northwind Regional Hosting Partners Group, based in the Bay, but its owner is in Farshore, even if",
    );
    await expectNothingCut(page);
    await question.getByRole("button", { name: "Cancel" }).click();
    await expect(control).toBeFocused();
    expect(gateway.sent).toEqual([]);

    await page.keyboard.press("Space");
    await question.getByRole("button", { name: "Switch on" }).click();
    await expect(control).toBeChecked();
    await expect(page.getByText(`${LONG} is on.`)).toBeVisible();
    expect(gateway.sent[0]!.body.companies).toEqual([LONG_COMPANY.id]);
  });

test("the cost makes no row higher and never has a line of its own @phone", async ({
  page,
}) => {
  const { gateway, settings } = await open(page);
  const height = async () =>
    (await settings
      .getByRole("listitem")
      .filter({ has: page.getByRole("switch", { name: "Slim" }) })
      .boundingBox())!.height;
  // Next to the first line of a name that has several.
  const figure = (await settings
    .getByText("7×", { exact: true })
    .boundingBox())!;
  const name = (await settings
    .getByRole("button", { name: `About ${LONG}` })
    .boundingBox())!;
  expect(figure.x).toBeGreaterThanOrEqual(name.x + name.width);
  expect(Math.abs(figure.y - name.y)).toBeLessThan(figure.height);
  await expect(settings.getByText("1×", { exact: true })).toBeVisible();
  const shown = await height();
  for (const model of gateway.where!.models) model.cost = null;
  await page.reload();
  await expect(
    settings.getByRole("button", { name: "About Slim" }),
  ).toBeVisible();
  await expect(settings.getByText("1×", { exact: true })).toHaveCount(0);
  expect(shown).toBe(await height());
});

test("very large text on a narrow screen keeps words of a long name whole beside its cost @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const { gateway, settings } = await open(page, true);
  const model = gateway.where!.models.find(({ name }) => name === "Bold")!;
  const name = settings.getByRole("button", { name: `About ${LONG}` });
  const measured = async (cost: typeof model.cost) => {
    model.cost = cost;
    await page.reload();
    await page.addStyleTag({ content: "html { font-size: 200% !important; }" });
    await expect(settings.getByText("12.5×", { exact: true })).toHaveCount(
      cost ? 1 : 0,
    );
    await expect(name).toBeVisible();
    return (await name.boundingBox())!;
  };
  const alone = await measured(null);
  const beside = await measured({ ...COSTLY, times: "12.5" });
  // The cost has given way: the name has all its width.
  expect(beside.height).toBe(alone.height);
  await expectNothingCut(page);
});

test("a name that is a button takes no more height than one that isn't @phone", async ({
  page,
}) => {
  const { gateway, settings } = await open(page);
  // Not the row: only with the companies it has a second line.
  const height = async () =>
    (await settings
      .getByRole("listitem")
      .filter({ has: page.getByRole("switch", { name: "Slim" }) })
      .locator("bdi")
      .first()
      .boundingBox())!.height;
  const before = await height();
  gateway.where = null;
  await page.reload();
  await expect(settings.getByRole("switch", { name: "Slim" })).toBeVisible();
  await expect(
    settings.getByRole("button", { name: "About Slim" }),
  ).toHaveCount(0);
  expect(before).toBe(await height());
});

for (const large of [false, true])
  test(`after a failed load models can only be disabled${large ? " with large text" : ""} @phone`, async ({
    page,
  }) => {
    const { gateway, settings } = await open(page, large);
    gateway.where = null;
    await page.reload();
    const notice = settings.getByText(/can't be read right now/);
    await expect(notice).toBeVisible();
    if (large)
      await page.addStyleTag({
        content: "html { font-size: 200% !important; }",
      });
    await expectNothingCut(page);
    await expectPressableTarget(
      settings.getByRole("button", { name: "Try again" }),
      36,
    );
    await expect(settings.getByRole("switch", { name: LONG })).toBeDisabled();
    await settings.getByRole("switch", { name: "Plain" }).click();
    await page.getByRole("button", { name: "Switch off" }).click();
    await expect(
      settings.getByRole("switch", { name: "Plain" }),
    ).not.toBeChecked();
  });
