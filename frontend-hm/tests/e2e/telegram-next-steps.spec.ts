import { expect, test } from "@playwright/test";

import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import {
  OWN,
  TELEGRAM_PAGE,
  telegramBot,
  telegramPage,
  telegramRow,
} from "./utils/telegram-page";

const settings = {
  timezone: "Europe/Lisbon",
  locale: "en-US",
  quiet_enabled: true,
  quiet_start: "21:00",
  quiet_end: "09:00",
  notify: "all" as const,
  summary_enabled: true,
  summary_time: "08:00",
};

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [768, 1024],
  [1280, 800],
] as const)
  test(`@workspace-smoke the last step leads to the bot's chat at ${width} px`, async ({
    page,
    context,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await context.route("https://t.me/**", (route) =>
      route.fulfill({ body: "Telegram fixture" }),
    );
    await page.setViewportSize({ width, height });
    await telegramPage(page, { bots: [telegramBot()], settings });
    await page.goto(`${TELEGRAM_PAGE}&telegram=chat&telegram_setup=1`);
    const setup = page.locator(".telegram-setup-dialog");
    const open = setup.getByRole("link", { name: "Open the chat" });
    const done = setup.getByRole("button", { name: "Done", exact: true });
    for (const large of [false, true]) {
      if (large)
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
      await expect(open).toBeInViewport({ ratio: 1 });
      await expect(done).toBeInViewport({ ratio: 1 });
      const [above, below] = [
        await open.boundingBox(),
        await done.boundingBox(),
      ];
      expect(above!.y + above!.height).toBeLessThanOrEqual(below!.y);
      for (const control of [open, done])
        await expectPressableTarget(control, width < 768 ? 44 : 36);
    }
    const opened = context.waitForEvent("page");
    await pressControl(page, open);
    const chat = await opened;
    await expect(chat).toHaveURL("https://t.me/fixture_bot");
    await chat.close();
    // The last step stays, for whoever comes back to it.
    await pressControl(page, done);
    await expect(setup).toHaveCount(0);
  });

for (const width of [360, 1280])
  test(`@workspace-smoke an owner who turned Telegram off reaches the setting at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height: 800 });
    await telegramPage(page, {
      bots: [
        telegramBot({
          agent_kind: "instance",
          agent_ref: OWN,
          agent_name: "Mira",
          health: "policy_off",
          policy: "off",
        }),
      ],
      policies: [{ instance_id: OWN, policy: "off" }],
    });
    await page.goto(TELEGRAM_PAGE);
    const row = telegramRow(page, `agent.${OWN}`);
    await expect(row).toContainText("You turned Telegram off for Mira.");
    const change = row.getByRole("link", { name: "Change it" });
    await expectPressableTarget(change, width < 768 ? 44 : 36);
    await pressControl(page, change);
    await expect(page).toHaveURL(
      new RegExp(`instance=${OWN}&tab=settings&section=telegram$`),
    );
    // Settings no longer lies over the page the button leads to.
    await expect(row).toHaveCount(0);
    await expect(
      page.getByRole("radio", { name: "No", exact: true }),
    ).toBeChecked();
  });

for (const [locale, start, end] of [
  // Browsers part the two with a narrow space of their own.
  ["en-US", "09:00\\sPM", "09:00\\sAM"],
  ["en-GB", "21:00", "09:00"],
] as const)
  test.describe(`a browser in ${locale}`, () => {
    // Hours away from the server's zone: the clock times must not move with it.
    test.use({ locale, timezoneId: "America/New_York" });
    for (const zh of [false, true])
      test(`@workspace-smoke the sentences show times its way, Chinese ${zh}`, async ({
        page,
      }) => {
        await telegramPage(page, { zh, bots: [telegramBot()], settings });
        await page.goto(TELEGRAM_PAGE);
        // The summary's own time lies inside the quiet hours.
        await expect(
          page.getByText(
            zh
              ? new RegExp(`^每天 ${end} 静音时段结束时，`)
              : new RegExp(`^At ${end}, when your quiet hours end, each synth`),
          ),
        ).toBeVisible();
        await expect(
          page.getByText(
            zh
              ? new RegExp(`^从 ${start} 到 ${end}，`)
              : new RegExp(`^From ${start} to ${end} messages`),
          ),
        ).toBeVisible();
      });
  });
