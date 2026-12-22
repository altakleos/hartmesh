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
    await page.route("**/api/channels/slack/connect", (route) =>
      route.fulfill({
        json: {
          provider: "slack",
          code: "made-up-code",
          attempt_id: "receipt",
          expires_in: 600,
        },
      }),
    );
    await page.route("**/api/channels/slack/connect/receipt", (route) =>
      route.fulfill({ json: { connection_id: null } }),
    );
    const connect = button(say("Connect my account", "连接我的账号"));
    await tabTo(page, connect, webkit);
    await page.keyboard.press("Enter");
    await expect(panel.getByText("connect made-up-code")).toBeVisible();
  });

const LONG = "Conversations of the workshop and the warehouse";

const slackPage = (page: "setup" | "ready") =>
  `${LIST.replace("=company", "=company/slack/")}${page}`;

/** The control itself is what a press at its top and bottom would reach. */
const uncovered = (control: Locator) =>
  control.evaluate((element) => {
    const { left, right, top, bottom } = element.getBoundingClientRect();
    return [top + 3, bottom - 3].every((y) =>
      element.contains(document.elementFromPoint((left + right) / 2, y)),
    );
  });

const largeText = (page: Page) =>
  page.addStyleTag({ content: "html{font-size:200%!important}" });

/** A browser that keeps what is copied. */
const keepCopies = (page: Page) =>
  page.addInitScript(() => {
    const copied: string[] = [];
    Object.assign(window, { copied });
    Object.defineProperty(navigator, "clipboard", {
      value: {
        writeText: (text: string) => Promise.resolve(void copied.push(text)),
      },
    });
  });

for (const [width, height] of [
  [360, 720],
  [768, 1024],
  [1280, 800],
] as const)
  test(`@workspace-smoke a press on a button half behind the bar counts at ${width} px`, async ({
    page,
    hasTouch,
  }) => {
    await page.setViewportSize({ width, height });
    await keepCopies(page);
    await companyApps(page, {
      apps: [
        {
          provider: "slack",
          display_name: "Slack",
          configured: false,
          // Under the other steps, so that the page can be scrolled either way.
          guide: {
            ...guide,
            steps: [...guide.steps.slice(1), guide.steps[0]!],
          },
        },
      ],
    });
    await page.goto(slackPage("setup"));
    const panel = page.getByRole("dialog");
    await panel.getByRole("button", { name: "Nothing filled in?" }).click();
    const copy = panel.getByRole("button", { name: "Copy the settings" });
    const bar = panel
      .getByRole("button", { name: "Save and start" })
      .locator("..");
    await copy.evaluate(
      (button, foot) => {
        const box = button.getBoundingClientRect();
        button.closest("section")!.scrollTop += box.top + box.height / 2 - foot;
      },
      (await bar.boundingBox())!.y,
    );
    const box = (await copy.boundingBox())!;
    const at = [box.x + box.width / 2, box.y + 6] as const;
    // Half of it is behind the bar.
    expect(await uncovered(copy)).toBe(false);
    if (hasTouch) await page.touchscreen.tap(...at);
    else await page.mouse.click(...at, { delay: 100 });
    await expect
      .poll(() =>
        page.evaluate(
          () => (window as unknown as { copied: string[] }).copied.length,
        ),
      )
      .toBe(1);
  });

for (const [width, height] of [
  [360, 640],
  [320, 640],
  [1280, 800],
] as const)
  test(`@workspace-smoke Tab goes on above the bar after the set-up at ${width} px`, async ({
    page,
    browserName,
  }) => {
    await page.setViewportSize({ width, height });
    await companyApps(page, {
      features: { branding: { product: { name: LONG } } },
      apps: [{ provider: "slack", display_name: LONG, bot_name: LONG, guide }],
    });
    await page.goto(slackPage("ready"));
    const panel = page.getByRole("dialog");
    await panel.getByRole("button", { name: "Connect my account" }).focus();
    const copy = panel.getByRole("button", { name: "Copy" });
    await tabTo(page, copy, browserName === "webkit");
    await expect.poll(() => uncovered(copy)).toBe(true);
  });

const refusal = Array.from(
  { length: 3 },
  () => "The maker refused the **bot key**. Open its page and copy it again.",
).join(" ");

for (const [width, height, large] of [
  [360, 400, false],
  [1280, 800, true],
  [360, 720, true],
] as const)
  test(`@workspace-smoke the refused field is in sight at ${width} by ${height} px, large text ${large}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await companyApps(page, {
      apps: [
        {
          provider: "slack",
          display_name: "Slack",
          configured: false,
          guide: {
            ...guide,
            refusals: { "bot-token-refused": both(refusal, refusal) },
          },
        },
      ],
    });
    await page.route("**/api/channels/slack/runtime-config", (route) =>
      route.fulfill({
        status: 400,
        json: {
          detail: {
            code: "bot-token-refused",
            params: { fields: ["bot_token"] },
          },
        },
      }),
    );
    await page.goto(slackPage("setup"));
    const panel = page.getByRole("dialog");
    const bot = panel.getByLabel("Bot token");
    await panel.getByLabel("App token").fill("xapp-made-up");
    await bot.fill("xoxb-made-up");
    if (large) await largeText(page);
    await bot.press("Enter");
    await expect(panel.getByRole("alert")).toBeAttached();
    await expect(bot).toBeFocused();
    await expect.poll(() => uncovered(bot)).toBe(true);
  });

test("@workspace-smoke a save that ends leaves the open question", async ({
  page,
}) => {
  const state = await companyApps(page, {
    apps: [{ provider: "slack", display_name: "Slack", guide }],
  });
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/channels/slack/runtime-config", async (route) => {
    await held;
    await route.fulfill({ json: state.apps[0] });
  });
  // The address as the product writes it, with its slashes encoded.
  await page.goto(slackPage("setup").replaceAll("/slack/", "%2Fslack%2F"));
  const panel = page.getByRole("dialog").first();
  await panel.getByLabel("App token").fill("xapp-made-up");
  await panel.getByLabel("Bot token").fill("xoxb-made-up");
  await panel.getByRole("button", { name: "Save", exact: true }).click();
  await panel.getByRole("button", { name: "Remove the keys" }).click();
  const question = page.getByRole("dialog", {
    name: "Remove the Slack keys?",
  });
  await expect(question).toBeVisible();
  const read = page.waitForResponse("**/api/channels/providers");
  release();
  await (await read).finished();
  // The page under the question says that the wait is over.
  await expect(page.locator("button", { hasText: /^Save$/ })).toBeAttached();
  await expect(question).toBeVisible();
  await question.getByRole("button", { name: "Cancel" }).click();
  // The keys were saved, so the page goes where a save leads.
  await expect(
    panel.getByRole("switch", { name: "Switch Slack on for the company" }),
  ).toBeVisible();
});

/** The words of a title that stand on two lines. */
const broken = (title: Locator) =>
  title.evaluate((element) => {
    const walk = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const parts: string[] = [];
    for (let node = walk.nextNode(); node; node = walk.nextNode())
      for (const word of node.textContent!.matchAll(/\S+/g)) {
        const range = document.createRange();
        range.setStart(node, word.index);
        range.setEnd(node, word.index + word[0].length);
        if (range.getClientRects().length > 1) parts.push(word[0]);
      }
    return parts;
  });

test("@workspace-smoke titles break between words at 360 px, large text", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 720 });
  await companyApps(page, {
    apps: [{ provider: "slack", display_name: "Slack", guide }],
  });
  await page.goto(slackPage("setup"));
  const panel = page.getByRole("dialog");
  const title = panel.getByRole("heading", { name: "Change the Slack keys" });
  await expect(title).toBeVisible();
  await largeText(page);
  expect(await broken(title)).toEqual([]);
});

const reason = Array.from(
  { length: 3 },
  () => "The maker opens no connection. Look at the app's page there.",
).join(" ");

for (const [width, height] of [
  [375, 553],
  [640, 400],
] as const)
  for (const [code, field] of [
    ["app-token-scope", "App token"],
    ["no-connection", null],
  ] as const)
    test(`@workspace-smoke the reason of ${code} is in sight at ${width} by ${height} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await companyApps(page, {
        apps: [
          {
            provider: "slack",
            display_name: "Slack",
            configured: false,
            guide: { ...guide, refusals: { [code]: both(reason, reason) } },
          },
        ],
      });
      await page.route("**/api/channels/slack/runtime-config", (route) =>
        route.fulfill({
          status: 400,
          json: {
            detail: {
              code,
              params: { fields: field ? ["app_token"] : [] },
            },
          },
        }),
      );
      await page.goto(slackPage("setup"));
      const panel = page.getByRole("dialog");
      await panel.getByLabel("App token").fill("xapp-made-up");
      await panel.getByLabel("Bot token").fill("xoxb-made-up");
      // Saved from the middle of the page, by the bar that is in sight there.
      await panel
        .getByRole("button", { name: "Nothing filled in?" })
        .evaluate((element) => {
          const section = element.closest("section")!;
          section.scrollTop = section.scrollHeight / 2;
        });
      const save = panel.getByRole("button", { name: "Save and start" });
      await save.click();
      const alert = panel.getByRole("alert");
      await expect(alert).toHaveCount(1);
      await expect.poll(() => uncovered(alert)).toBe(true);
      if (field) {
        const input = panel.getByLabel(field);
        await expect(input).toBeFocused();
        await expect.poll(() => uncovered(input)).toBe(true);
        const gap =
          (await alert.boundingBox())!.y -
          ((await input.boundingBox())!.y +
            (await input.boundingBox())!.height);
        expect(gap).toBeGreaterThanOrEqual(0);
        expect(gap).toBeLessThan(12);
        expect(
          (await input.getAttribute("aria-describedby"))!.split(" "),
        ).toContain(await alert.getAttribute("id"));
      } else {
        await expect(save).toBeFocused();
        await expect.poll(() => uncovered(save)).toBe(true);
      }
    });

for (const width of [360, 1280])
  test(`the company's Telegram title is read whole at ${width} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 720 });
    await companyApps(page);
    await page.goto(`${LIST}/telegram`);
    const title = page
      .getByRole("dialog")
      .getByRole("heading", { name: "Telegram for the company" });
    await expect(title).toBeVisible();
    expect(
      await title.evaluate((node) => node.scrollWidth - node.clientWidth),
    ).toBeLessThanOrEqual(0);
    expect(await broken(title)).toEqual([]);
  });

/** Words that are broken although a line of the title would hold them. */
const needlesslyBroken = async (title: Locator) => {
  const parts = await broken(title);
  return title.evaluate(
    (element, words) =>
      words.filter((word) => {
        const whole = document.createElement("span");
        whole.style.cssText = "position:absolute;white-space:nowrap";
        whole.textContent = word;
        element.append(whole);
        const { width } = whole.getBoundingClientRect();
        whole.remove();
        // The line is the whole room between the two buttons, picture or not.
        const bar = element.parentElement!.parentElement!;
        const [back, close] = [...bar.querySelectorAll(":scope > button")].map(
          (button) => button.getBoundingClientRect(),
        );
        const gap = parseFloat(getComputedStyle(bar).columnGap);
        return width <= close!.left - back!.right - 2 * gap;
      }),
    parts,
  );
};

for (const width of [320, 360])
  for (const zh of [false, true])
    test(`an app's titles keep their words at ${width} px, large text, Chinese ${zh}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 640 });
      const [provider, name] = zh ? ["wecom", "企业微信"] : ["slack", "Slack"];
      await companyApps(page, {
        zh,
        apps: [{ provider, display_name: name }],
      });
      for (const [app, heading] of [
        [`${provider}/connect`, zh ? `连接 ${name}` : `Connect ${name}`],
        [
          "company/telegram",
          zh ? "公司的 Telegram" : "Telegram for the company",
        ],
      ]) {
        await page.goto(`${LIST.replace("=company", "=")}${app}`);
        const title = page
          .getByRole("dialog")
          .getByRole("heading", { name: heading });
        await expect(title).toBeVisible();
        await largeText(page);
        expect(await needlesslyBroken(title)).toEqual([]);
        // Words wider than the line still break; the page keeps its room.
        const bar = (await title.locator("../..").boundingBox())!;
        expect(bar.height).toBeLessThan(360);
      }
    });
