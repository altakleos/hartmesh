import { test, expect, type Locator, type Page } from "@playwright/test";

import { companyApps } from "./utils/company-apps";

const LIST = "/workspace/chats/new?settings=channels&chat_app=company";

const both = (en: string, zh: string) => ({ en, zh });
const step = (key: string, title: string) => ({
  title: both(title, `中 ${title}`),
  text: null,
  link: null,
  do: Array.from({ length: 4 }, (_, at) =>
    both(
      `Find the **page** for part ${at + 1}, and copy what it shows.`,
      `打开第 ${at + 1} 部分的**页面**，复制其中显示的内容。`,
    ),
  ),
  note: null,
  paste: null,
  key,
});
const guide = {
  intro: both("Make a paper app first.", "先制作一个纸上应用。"),
  steps: [
    {
      title: both("Make it", "制作"),
      text: null,
      link: {
        label: both("Visit the maker", "打开制作页面"),
        url: "https://maker.example.test/new",
      },
      do: [both("Press **Go**.", "按**开始**。")],
      note: null,
      paste: {
        label: both("Nothing filled in?", "没有填好？"),
        text: both("Copy them by hand.", "请手动复制。"),
        settings: JSON.stringify(
          { name: "Harbor", address: "x".repeat(120) },
          null,
          2,
        ),
      },
      key: null,
    },
    step("app_token", "Door key"),
    step("bot_token", "Bot key"),
  ],
  keys: {
    app_token: { begins: "xapp-", again: null },
    bot_token: { begins: "xoxb-", again: null },
  },
  refusals: {},
  channel: null,
};

/** Tab until the control has the focus, as somebody without a mouse does. */
async function tabTo(page: Page, control: Locator, webkit: boolean) {
  for (let press = 0; press < 40; press++) {
    if (await control.evaluate((element) => element === document.activeElement))
      return;
    await page.keyboard.press(webkit ? "Alt+Tab" : "Tab");
  }
  await expect(control).toBeFocused();
}

/** In the window and not under the bar that stays at the foot. */
async function seen(control: Locator, bar: Locator) {
  await expect
    .poll(async () => {
      const part = (await control.boundingBox())!;
      const foot = (await bar.boundingBox())!;
      return part.y >= 0 && part.y + part.height <= foot.y + 1;
    })
    .toBe(true);
}

const sideways = (page: Page) =>
  page
    .getByRole("dialog")
    .evaluate((dialog) =>
      Math.max(
        document.documentElement.scrollWidth - innerWidth,
        ...[dialog, ...dialog.querySelectorAll("section, form, li")].map(
          (element) => element.scrollWidth - element.clientWidth,
        ),
      ),
    );

for (const [width, height, zh] of [
  [360, 720, false],
  [768, 1024, true],
  [1280, 800, false],
] as const)
  test(`@workspace-smoke an app is set up by keyboard at ${width} px, Chinese ${zh}`, async ({
    page,
    browserName,
  }) => {
    const webkit = browserName === "webkit";
    const say = (en: string, cn: string) => (zh ? cn : en);
    await page.setViewportSize({ width, height });
    // A browser that lets nothing be copied.
    await page.addInitScript(() =>
      Object.defineProperty(navigator, "clipboard", {
        value: { writeText: () => Promise.reject(new Error("refused")) },
      }),
    );
    const state = await companyApps(page, {
      zh,
      apps: [
        {
          provider: "slack",
          display_name: "Slack",
          configured: false,
          guide,
        },
      ],
    });
    let posts = 0;
    await page.route("**/api/channels/slack/runtime-config", (route) => {
      posts += 1;
      Object.assign(state.apps[0]!, {
        configured: true,
        switched_on: true,
        bot_name: "Skipper",
      });
      return route.fulfill({ json: state.apps[0] });
    });
    await page.goto(LIST);
    const panel = page.getByRole("dialog");
    const button = (name: string) =>
      panel.getByRole("button", { name, exact: true });
    const open = button(say("Set up: Slack", "设置：Slack"));
    await open.focus();
    await page.keyboard.press("Enter");
    await expect(
      panel.getByRole("heading", { name: say("Set up Slack", "设置 Slack") }),
    ).toBeFocused();
    const save = button(say("Save and start", "保存并启动"));
    const bar = save.locator("..");
    await expect(save).toBeInViewport({ ratio: 1 });
    const link = panel.getByRole("link", {
      name: say("Visit the maker", "打开制作页面"),
    });
    await expect(link).toHaveAttribute("target", "_blank");
    const paste = button(say("Nothing filled in?", "没有填好？"));
    await tabTo(page, paste, webkit);
    await page.keyboard.press("Enter");
    const settings = panel.locator("pre");
    await tabTo(page, settings, webkit);
    await tabTo(page, button(say("Copy the settings", "复制设置")), webkit);
    await page.keyboard.press("Enter");
    await expect(panel.getByRole("alert")).toHaveText(
      say("Select the settings and copy them.", "请选择并复制设置。"),
    );
    await expect(settings).toBeFocused();
    expect(await sideways(page)).toBeLessThanOrEqual(1);

    const door = panel.getByLabel(say("App token", "应用令牌"));
    const bot = panel.getByLabel(say("Bot token", "机器人令牌"));
    await tabTo(page, door, webkit);
    await seen(door, bar);
    await page.keyboard.type("xoxb-made-up");
    await tabTo(page, bot, webkit);
    await seen(bot, bar);
    await page.keyboard.type("xapp-made-up");
    await page.keyboard.press("Enter");
    await expect(panel.getByRole("alert").last()).toHaveText(
      say(
        "The two keys are the wrong way round. The bot token begins with xoxb-, the app token with xapp-.",
        "两个密钥填反了。机器人令牌以 xoxb- 开头，应用令牌以 xapp- 开头。",
      ),
    );
    await expect(door).toBeFocused();
    await seen(door, bar);
    await expect(save).toBeInViewport({ ratio: 1 });
    expect(posts).toBe(0);
    await door.fill("xapp-made-up");
    await bot.fill("xoxb-made-up");
    await tabTo(page, save, webkit);
    await page.keyboard.press("Enter");

    await expect(
      panel.getByText(say("Slack is on.", "Slack 已开启。")),
    ).toBeVisible();
    expect(posts).toBe(1);
    expect(page.url()).not.toContain("made-up");
    const done = button(say("Done", "完成"));
    await expect(done).toBeInViewport({ ratio: 1 });
    await tabTo(page, button(say("Copy", "复制")), webkit);
    await page.keyboard.press("Enter");
    await expect(panel.getByRole("alert")).toHaveText(
      say("Select the message and copy it.", "请选择并复制消息。"),
    );
    expect(
      await page.evaluate(() => window.getSelection()!.toString()),
    ).toContain("Slack");
    expect(await sideways(page)).toBeLessThanOrEqual(1);
    // Back does not return to the form that was filled in.
    await page.goBack();
    const flip = panel.getByRole("switch", {
      name: say("Switch Slack on for the company", "为公司开启 Slack"),
    });
    await expect(flip).toBeVisible();
    const tell = button(say("Tell the others: Slack", "告诉其他人：Slack"));
    await tell.focus();
    await page.keyboard.press("Enter");
    const connect = button(say("Connect my account", "连接我的账号"));
    await tabTo(page, connect, webkit);
    await page.keyboard.press("Enter");
    await expect(button(say("Connect Slack", "连接 Slack"))).toBeVisible();
  });
